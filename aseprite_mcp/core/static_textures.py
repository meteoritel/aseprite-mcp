"""Source ordering and leaf-name expansion for separate PNG textures."""

from ntpath import isreserved
import os
from pathlib import Path
import re
from string import Formatter
import tempfile
from typing import Annotated, Literal

from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image
from pydantic import AfterValidator, Field

from .contracts import ContractModel, FrameIndex, LayerPath, PositiveInt
from .pixel_metrics import Coordinate
from .operations import run_operation
from .static_delivery import Publication, TextureOverwrite


class TextureDiagnostic(ContractModel):
    level: Literal["warning", "info"]
    code: str
    slot: str
    message: str
    layer_path: LayerPath | None = None
    samples: list[Coordinate] = []
    local_samples: list[Coordinate] = []


class TextureSource(ContractModel):
    frame_index: int | None = None
    stage_index: int | None = None
    slice_name: str | None = None


class TextureMapping(TextureSource):
    png: str


class StaticReceipt(Publication):
    overwrite: TextureOverwrite
    filename: str
    textures: list[TextureMapping]
    diagnostics: list[TextureDiagnostic]


def _png_name(name: str) -> str:
    if (Path(name).name != name or "/" in name or "\\" in name or isreserved(name)
            or ":" in name or Path(name).suffix.lower() != ".png"):
        raise ValueError(f"Expected a single PNG filename, got {name!r}")
    return name


PngNames = Annotated[list[Annotated[str, AfterValidator(_png_name)]], Field(min_length=1)]


def texture_targets(
    sources: list[TextureSource], stem: str, root: Path, pattern: str | None, filenames: list[str] | None,
) -> list[TextureMapping]:
    if filenames is not None and len(filenames) != len(sources):
        raise ToolError("filenames length must match the selected sources")
    targets = []
    seen: dict[str, TextureSource] = {}
    for index, source in enumerate(sources):
        if filenames is not None:
            name = filenames[index]
        else:
            fields = {"stem": stem, **source.model_dump(exclude_none=True)}
            try:
                for _, field, spec, conversion in Formatter().parse(pattern):
                    if field is None:
                        continue
                    if field not in fields or conversion:
                        raise ToolError(f"Unsupported filename field {field!r} for {source}")
                    if spec and (not isinstance(fields[field], int) or not re.fullmatch(r"0?[1-9]\d?d", spec)):
                        raise ToolError(f"Use an integer format such as 02d for {field}")
                name = _png_name(pattern.format_map(fields))
            except ValueError as exc:
                raise ToolError(f"Invalid filename_pattern: {exc}") from exc

        target = root / name
        key = os.path.normcase(str(target.resolve()))
        if key in seen:
            raise ToolError(f"Duplicate destination {target}: {seen[key]} and {source}")
        seen[key] = source
        targets.append(TextureMapping(**source.model_dump(), png=str(target)))
    return targets


def frame_sources(frames: list[int]) -> list[TextureSource]:
    return [TextureSource(frame_index=frame, stage_index=i) for i, frame in enumerate(frames)]


class _FrameSnapshot(ContractModel):
    size: tuple[PositiveInt, PositiveInt]
    frames: list[FrameIndex]


async def composite_frames(
    filename: str, *, frame_index: int | None = None, frame_indices: list[int] | None = None,
    tag_name: str = "", square_max_pixels: int | None = None,
) -> tuple[list[int], list[Image.Image]]:
    """Select frames in timeline order for tags and preserve explicit ordering."""
    with tempfile.TemporaryDirectory(prefix="aseprite-frames-") as directory:
        snapshot = await run_operation(
            "snapshot_frames", {
                "directory": directory, "frames": [frame_index] if frame_index is not None else frame_indices,
                "tag": tag_name, "square_max_pixels": square_max_pixels,
            }, _FrameSnapshot, filename=filename,
        )
        images = []
        for index, frame in enumerate(snapshot.frames, start=1):
            try:
                with Image.open(Path(directory) / f"{index}.png") as raw:
                    if raw.size != snapshot.size:
                        raise ToolError(f"Frame {frame} dimensions {raw.size} do not match {snapshot.size}")
                    images.append(raw.convert("RGBA"))
            except (OSError, Image.DecompressionBombError) as exc:
                raise ToolError(f"Could not read rendered frame {frame}: {exc}") from exc
        return snapshot.frames, images
