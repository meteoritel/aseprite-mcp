"""Full-cube template layouts, texture ownership and visible group sampling."""

from dataclasses import dataclass
from itertools import islice
from pathlib import Path
import tempfile
from typing import Literal

from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image

from .contracts import ContractModel, LayerPath, Region
from .editing import NATIVE_EXTENSIONS
from .minecraft_geometry import FaceDirection
from .operations import run_operation
from .pixel_metrics import Coordinate
from .region_read import MAX_REGION_PIXELS, check_region_budget
from .results import SliceInfo

BlockTemplate = Literal["cube_all", "cube_column", "cube_bottom_top", "orientable", "orientable_with_bottom", "cube"]
DIRECTIONS: tuple[FaceDirection, ...] = ("up", "down", "north", "south", "east", "west")


@dataclass(frozen=True, slots=True)
class Template:
    origins: dict[str, Coordinate]
    faces: dict[FaceDirection, str]
    particle: str

    @property
    def columns(self) -> int:
        return 1 + max(x for x, _ in self.origins.values())

    @property
    def rows(self) -> int:
        return 1 + max(y for _, y in self.origins.values())

    def layout(self, size: int) -> dict[str, Region]:
        return {
            name: Region(x=x * size, y=y * size, width=size, height=size)
            for name, (x, y) in self.origins.items()
        }


def _sided(top: str, bottom: str, front: str = "side") -> dict[FaceDirection, str]:
    return {"up": top, "down": bottom, "north": front, "south": "side", "east": "side", "west": "side"}


TEMPLATES: dict[BlockTemplate, Template] = {
    "cube_all": Template({"all": (0, 0)}, dict.fromkeys(DIRECTIONS, "all"), "all"),
    "cube_column": Template({"end": (0, 0), "side": (0, 1)}, _sided("end", "end"), "side"),
    "cube_bottom_top": Template(
        {"top": (0, 0), "side": (0, 1), "bottom": (0, 2)}, _sided("top", "bottom"), "side",
    ),
    "orientable": Template(
        {"top": (0, 0), "front": (0, 1), "side": (1, 1)}, _sided("top", "top", "front"), "front",
    ),
    "orientable_with_bottom": Template(
        {"top": (0, 0), "front": (0, 1), "side": (1, 1), "bottom": (0, 2)},
        _sided("top", "bottom", "front"), "front",
    ),
    "cube": Template(
        {"up": (1, 0), "west": (0, 1), "south": (1, 1), "east": (2, 1), "north": (3, 1), "down": (1, 2)},
        {direction: direction for direction in DIRECTIONS}, "south",
    ),
}


class BlockDiagnostic(ContractModel):
    level: Literal["warning", "info"]
    code: str
    slot: str
    message: str
    layer_path: LayerPath | None = None
    samples: list[Coordinate] = []
    local_samples: list[Coordinate] = []


class _Structure(ContractModel):
    width: int
    height: int
    slices: list[SliceInfo]
    groups: list[str]

    def match(self, template: BlockTemplate) -> int:
        rule = TEMPLATES[template]
        size, remainder = divmod(self.width, rule.columns)
        if remainder or size == 0 or self.height != size * rule.rows:
            raise ToolError(f"{template} requires {rule.columns}N x {rule.rows}N, got {self.width}x{self.height}")
        for name, rect in rule.layout(size).items():
            matches = [item for item in self.slices if item["name"] == name]
            if len(matches) != 1 or self.groups.count(name) != 1:
                raise ToolError(f"{template} requires one slice and one top-level group named {name!r}")
            item = matches[0]
            actual = Region(x=item["x"], y=item["y"], width=item["width"], height=item["height"])
            if actual != rect:
                raise ToolError(f"{template} slot {name}: expected {rect}, got {actual}")
        return size

    def identify(self, template: BlockTemplate | None) -> tuple[BlockTemplate, int]:
        if template:
            return template, self.match(template)
        matches = []
        errors = []
        for name in TEMPLATES:
            try:
                matches.append((name, self.match(name)))
            except ToolError as exc:
                errors.append(str(exc))
        if not matches:
            raise ToolError("No matching block template. " + " / ".join(errors))
        if len(matches) > 1:
            raise ToolError(f"Ambiguous block layout {matches}. Specify template.")
        return matches[0]


@dataclass(slots=True)
class BlockSource:
    filename: str
    source_kind: Literal["native", "png"]
    template: BlockTemplate
    size: int
    images: dict[str, Image.Image]
    diagnostics: list[BlockDiagnostic]

    @property
    def rule(self) -> Template:
        return TEMPLATES[self.template]

    @property
    def slots(self) -> dict[str, Region]:
        return self.rule.layout(self.size)

    def inspect_pixels(self) -> None:
        seen: dict[bytes, str] = {}
        for name, rect in self.slots.items():
            image = self.images[name]
            alpha = image.getchannel("A")
            low, high = alpha.getextrema()
            if low < 255:
                samples = list(islice(
                    ((x, y) for y in range(self.size) for x in range(self.size) if alpha.getpixel((x, y)) < 255), 12,
                ))
                self.diagnostics.append(BlockDiagnostic(
                    level="warning", code="empty_slot" if high == 0 else "non_opaque", slot=name,
                    message="Empty slot" if high == 0 else "Opaque full cube expected. PNG keeps source alpha.",
                    local_samples=samples, samples=[(rect.x+x, rect.y+y) for x, y in samples],
                ))
            pixels = image.tobytes()
            if pixels in seen:
                self.diagnostics.append(BlockDiagnostic(
                    level="info", code="duplicate_slot", slot=name, message=f"Identical to {seen[pixels]}",
                ))
            else:
                seen[pixels] = name


async def load_block(filename: str, template: BlockTemplate | None, *, allow_png: bool = False) -> BlockSource:
    suffix = Path(filename).suffix.lower()
    if allow_png and suffix == ".png":
        if template not in (None, "cube_all"):
            raise ToolError("External PNG review requires cube_all")
        with Image.open(filename) as raw:
            if raw.format != "PNG" or raw.width != raw.height or raw.n_frames != 1:
                raise ToolError("Expected a single square PNG")
            check_region_budget(Region(width=raw.width, height=raw.height), MAX_REGION_PIXELS)
            source = BlockSource(filename, "png", "cube_all", raw.width, {"all": raw.convert("RGBA")}, [])
    else:
        if suffix not in NATIVE_EXTENSIONS:
            raise ToolError("Expected a native .aseprite or .ase block project")
        shape = await run_operation("block_structure", {}, _Structure, filename=filename)
        name, size = shape.identify(template)
        check_region_budget(Region(width=size, height=size), MAX_REGION_PIXELS)
        with tempfile.TemporaryDirectory(prefix="aseprite-block-") as directory:
            targets = {slot: str(Path(directory) / f"{slot}.png") for slot in TEMPLATES[name].origins}
            findings = await run_operation("block_snapshot", {"targets": targets}, list[BlockDiagnostic], filename=filename)
            images = {}
            for slot, path in targets.items():
                with Image.open(path) as png:
                    images[slot] = png.convert("RGBA")
            source = BlockSource(filename, "native", name, size, images, findings)
    source.inspect_pixels()
    return source
