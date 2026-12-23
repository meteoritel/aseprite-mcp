"""Source ordering and leaf-name expansion for separate PNG textures."""

from ntpath import isreserved
import os
from pathlib import Path
import re
from string import Formatter
import tempfile
from typing import Literal

from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image

from .contracts import ContractModel
from .minecraft_block import BlockDiagnostic
from .operations import run_operation
from .static_delivery import Publication


class TextureSource(ContractModel):
    frame_index: int | None = None
    stage_index: int | None = None
    slice_name: str | None = None


class TextureMapping(TextureSource):
    png: str


class StaticReceipt(Publication):
    filename: str
    textures: list[TextureMapping]
    diagnostics: list[BlockDiagnostic]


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
                name = pattern.format_map(fields)
            except ValueError as exc:
                raise ToolError(f"Invalid filename_pattern: {exc}") from exc

        if (Path(name).name != name or "/" in name or "\\" in name or isreserved(name)
                or ":" in name or Path(name).suffix.lower() != ".png"):
            raise ToolError(f"Expected a single PNG filename for {source}: {name!r}")
        target = root / name
        key = os.path.normcase(str(target.resolve()))
        if key in seen:
            raise ToolError(f"Duplicate destination {target}: {seen[key]} and {source}")
        seen[key] = source
        targets.append(TextureMapping(**source.model_dump(), png=str(target)))
    return targets


async def composite_frames(filename: str, frames: list[int], size: tuple[int, int]) -> list[Image.Image]:
    with tempfile.TemporaryDirectory(prefix="aseprite-frames-") as directory:
        targets = [
            {"source": filename, "frame": frame, "path": str(Path(directory) / f"{index}.png")}
            for index, frame in enumerate(frames)
        ]
        await run_operation("render_contact_frames", {"targets": targets}, Literal[True])
        images = []
        for target in targets:
            try:
                with Image.open(target["path"]) as raw:
                    if raw.size != size:
                        raise ToolError(f"Frame {target['frame']} dimensions {raw.size} do not match {size}")
                    images.append(raw.convert("RGBA"))
            except (OSError, Image.DecompressionBombError) as exc:
                raise ToolError(f"Could not read rendered frame {target['frame']}: {exc}") from exc
        return images
