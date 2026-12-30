"""Full-cube template layouts, texture ownership and visible group sampling."""

from dataclasses import dataclass
import io
from itertools import islice
from pathlib import Path
import tempfile
from typing import Literal

from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image

from ..contracts import ContractModel, Region
from ..editing import NATIVE_EXTENSIONS
from ..file_publication import FileCondition
from ..operations import run_operation
from ..pixel_metrics import Coordinate
from ..region_read import MAX_REGION_PIXELS, check_region_budget
from ..static_textures import TextureDiagnostic
from .geometry import FaceDirection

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


class _BlockSnapshot(ContractModel):
    template: BlockTemplate
    size: int
    diagnostics: list[TextureDiagnostic]


@dataclass(slots=True)
class BlockSource:
    filename: str
    source_kind: Literal["native", "png"]
    template: BlockTemplate
    size: int
    images: dict[str, Image.Image]
    diagnostics: list[TextureDiagnostic]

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
                    ((i % self.size, i // self.size) for i, a in enumerate(alpha.tobytes()) if a < 255), 12,
                ))
                self.diagnostics.append(TextureDiagnostic(
                    level="warning", code="empty_slot" if high == 0 else "non_opaque", slot=name,
                    message="Empty slot" if high == 0 else "Opaque full cube expected. PNG keeps source alpha.",
                    local_samples=samples, samples=[(rect.x+x, rect.y+y) for x, y in samples],
                ))
            pixels = image.tobytes()
            if pixels in seen:
                self.diagnostics.append(TextureDiagnostic(
                    level="info", code="duplicate_slot", slot=name, message=f"Identical to {seen[pixels]}",
                ))
            else:
                seen[pixels] = name


def _square_png_bytes(content: bytes) -> Image.Image:
    try:
        with Image.open(io.BytesIO(content)) as raw:
            if raw.format != "PNG" or raw.width != raw.height or raw.n_frames != 1:
                raise ToolError("Expected a single square PNG")
            check_region_budget(Region(width=raw.width, height=raw.height), MAX_REGION_PIXELS)
            return raw.convert("RGBA")
    except (OSError, Image.DecompressionBombError) as exc:
        raise ToolError(f"Cannot read square PNG: {exc}") from exc


async def load_block(project: FileCondition, template: BlockTemplate | None, *, png: bytes | None = None) -> BlockSource:
    filename = str(project.path)
    if png is not None:
        if template not in (None, "cube_all"):
            raise ToolError("External PNG review requires cube_all")
        image = _square_png_bytes(png)
        source = BlockSource(filename, "png", "cube_all", image.width, {"all": image}, [])
    else:
        if project.path.suffix.lower() not in NATIVE_EXTENSIONS:
            raise ToolError("Expected a native .aseprite or .ase block project")
        candidates = [template] if template is not None else list(TEMPLATES)
        layouts = [
            {"name": name, "columns": TEMPLATES[name].columns, "rows": TEMPLATES[name].rows,
             "origins": TEMPLATES[name].origins}
            for name in candidates
        ]
        with tempfile.TemporaryDirectory(prefix="aseprite-block-") as directory:
            snapshot = await run_operation(
                "block_snapshot", {"layouts": layouts, "directory": directory, "max_pixels": MAX_REGION_PIXELS},
                _BlockSnapshot, filename=filename,
            )
            images = {}
            for slot in TEMPLATES[snapshot.template].origins:
                with Image.open(Path(directory) / f"{slot}.png") as tile:
                    images[slot] = tile.convert("RGBA")
            source = BlockSource(
                filename, "native", snapshot.template, snapshot.size, images, snapshot.diagnostics,
            )
    source.inspect_pixels()
    return source
