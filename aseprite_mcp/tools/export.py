"""Native-project exports, exact artifact publication and Java textures."""

import json
import os
import re
import shutil
import tempfile
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from hashlib import file_digest
from ntpath import isreserved
from pathlib import Path
from typing import Annotated, Literal

from PIL import Image
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ..core.colors import parse_hex_color
from ..core.commands import AsepriteCommand
from ..core.contracts import Byte, ContractModel, ExportScale, FrameIndex, GuiSpriteTarget, HexColor, LayerPath, LayerRef, Point, PositiveInt, Region, ToolOutput, validate_export_scale
from ..core.editing import NATIVE_EXTENSIONS, edit_output, execute_edit_operation, execute_edit_with_data, native_project_path, validate_native_project
from ..core.gif import is_gif, read_gif
from ..core.inspection import read_sprite_info
from ..core.operations import run_operation
from ..core.png_encoding import PngEncoding, PngEncodingResult, apply_png_encoding, describe_png_encoding
from ..core.preview_render import AUTO_PREVIEW_MAX_PIXELS
from ..core.raster_import import prepare_import_image
from ..core.region_read import MAX_REGION_PIXELS, check_region_budget
from ..core.results import (
    AnimationGifDelivery, AnimationGifExportReceipt, EditReceipt, ExportReceipt, GifArtifact, GifExportReceipt,
    ImportReceipt, ImportResult, SliceTextureDelivery, TextureDelivery,
)
from ..core.state import get_review_directory, prepare_filename
from ..core.workflow import build_next_steps

REVIEW_SCALE = 8
MILLISECONDS_PER_TICK = 50


def _output_path(filename: str, extension: str = "") -> Path:
    if not filename:
        raise ToolError("Specify an explicit output path")
    path = Path(prepare_filename(filename, must_exist=False, anchor=False))
    if extension and path.suffix.lower() != extension:
        path = Path(str(path) + extension)
    return path


@contextmanager
def _export_directory(target: Path):
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".aseprite-export-", dir=target.parent) as directory:
            yield Path(directory)
    except OSError as exc:
        raise ToolError(f"Could not export '{target}': {exc}") from exc


def _image_size(path: Path) -> tuple[int, int]:
    with Image.open(path) as image:
        image.load()
        return image.size


def _generated_images(directory: Path, requested: Path) -> list[Path]:
    pattern = re.compile(re.escape(requested.stem) + r"(\d*)" + re.escape(requested.suffix), re.IGNORECASE)
    produced = [path for path in directory.iterdir() if path.is_file() and pattern.fullmatch(path.name)]
    if not produced:
        raise ToolError("Aseprite exited successfully but wrote no output file")
    for path in produced:
        if path.suffix.lower() in (".ase", ".aseprite"):
            validate_native_project(str(path))
        else:
            _image_size(path)
    return sorted(produced, key=lambda path: int(pattern.fullmatch(path.name).group(1) or 0))


def _require_distinct_paths(paths: list[Path]) -> None:
    seen = set()
    for path in paths:
        key = os.path.normcase(str(path.resolve()))
        if key in seen:
            raise ToolError(f"Export outputs must have distinct paths: {path}")
        seen.add(key)


def _encoding_suffix(results: list[tuple[str, PngEncodingResult]]) -> str:
    notes = []
    for label, result in results:
        note = describe_png_encoding(result)
        if note:
            notes.append(f"{label}: {note}" if label else note)
    return f" ({'; '.join(notes)})" if notes else ""


def _publish_files(files: list[tuple[Path, Path]]) -> None:
    """Prepare each file beside its target and restore ordinary failed publishes."""
    _require_distinct_paths([target for _, target in files])
    prepared, applied, retained = [], [], set()
    try:
        for source, target in files:
            target.parent.mkdir(parents=True, exist_ok=True)
            directory = Path(tempfile.mkdtemp(prefix=".aseprite-publish-", dir=target.parent))
            replacement = directory / "new"
            backup = directory / "previous"
            record = (directory, replacement, backup, target, target.exists())
            prepared.append(record)
            shutil.copyfile(source, replacement)
            if record[4]:
                shutil.copyfile(target, backup)
        for record in prepared:
            os.replace(record[1], record[3])
            applied.append(record)
    except OSError as exc:
        recovery = []
        for directory, replacement, backup, target, existed in reversed(applied):
            try:
                if existed:
                    os.replace(backup, target)
                else:
                    target.unlink()
            except OSError as restore_error:
                retained.add(directory)
                recovery.append(f"'{target}': {restore_error}; backup: {backup}")
        detail = " Recovery needed: " + "; ".join(recovery) if recovery else ""
        raise ToolError(f"Could not publish export: {exc}.{detail}") from exc
    finally:
        for directory, *_ in prepared:
            if directory not in retained:
                shutil.rmtree(directory)


def _select_frames(info: dict, frame_index: int | None = None, tag_name: str = "") -> tuple[list[int], str]:
    if frame_index is not None and tag_name:
        raise ToolError("Select either frame_index or tag_name")
    if frame_index is not None:
        if not 1 <= frame_index <= info["frames"]:
            raise ToolError(f"Frame index {frame_index} out of range (sprite has {info['frames']} frames, 1-based)")
        return [frame_index], "forward"
    if tag_name:
        tag = next((tag for tag in info["tags"] if tag["name"] == tag_name), None)
        if tag is None:
            raise ToolError(f"Tag not found: {tag_name}")
        return list(range(tag["from"], tag["to"] + 1)), tag["direction"]
    return list(range(1, info["frames"] + 1)), "forward"


def _frame_filter(frames: list[int]) -> list[str]:
    return ["--frame-range", f"{frames[0] - 1},{frames[-1] - 1}"]


def _read_sheet_data(path: Path, expected_frames: int) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        frames = data["frames"]
        if not isinstance(frames, (list, dict)) or len(frames) != expected_frames:
            raise ValueError("wrong frame collection")
        return data
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ToolError(f"Aseprite returned invalid sheet metadata: {exc}") from exc


def _export_receipt(files: list[tuple[Path, Path]]) -> ExportReceipt | GifExportReceipt:
    filenames = [str(target) for _, target in files]
    gifs = [read_gif(staged, published_path=target) for staged, target in files if is_gif(target)]
    if gifs:
        return GifExportReceipt(files=filenames, gif_artifacts=gifs)
    return ExportReceipt(files=filenames)


async def export_sprite(*, filename: str = "", output_filename: str, format: str = "png") -> ToolOutput[GifExportReceipt | ExportReceipt]:
    """Export the sprite as GIF or still images.

    Args:
        filename: Native project, defaults to active.
        output_filename: Destination. Still sequences are numbered.
        format: Output format, e.g. png or gif.
    """
    filename = prepare_filename(filename)
    target = _output_path(output_filename, "." + format.lower())
    with _export_directory(target) as directory:
        staged = directory / target.name
        await AsepriteCommand.run_command(["--batch", filename, "--save-as", str(staged)])
        produced = _generated_images(directory, staged)
        files = [(path, target.parent / path.name) for path in produced]
        receipt = _export_receipt(files)
        _publish_files(files)
    return ToolOutput(summary="Sprite exported to " + ", ".join(receipt.files), data=receipt)


async def copy_sprite(*, filename: str = "", output_filename: str, overwrite: bool = False) -> ToolOutput[ExportReceipt]:
    """Copy a native project, preserving layers, groups, frames, tags and slices.

    Args:
        filename: Source project (defaults to the active file)
        output_filename: New native project path
        overwrite: Replace an existing destination (default False)
    """
    filename = prepare_filename(filename)
    target = native_project_path(str(_output_path(output_filename)))
    if os.path.exists(target) and not overwrite:
        raise ToolError(f"Output file already exists: {target}")
    if os.path.exists(target) and os.path.samefile(filename, target):
        receipt = ExportReceipt(files=[str(target)])
        return ToolOutput(summary=f"Sprite already at {target}", data=receipt, next=build_next_steps("copy_sprite", data=receipt))
    await execute_edit_operation("copy_sprite", {}, filename, output_filename=target)
    receipt = ExportReceipt(files=[str(target)])
    return ToolOutput(summary=f"Sprite copied to {target}", data=receipt, next=build_next_steps("copy_sprite", data=receipt))


async def export_frame(*, filename: str = "", frame_index: FrameIndex, output_filename: str, scale: ExportScale = 1,
                       png_encoding: PngEncoding = "default") -> ToolOutput[ExportReceipt]:
    """Export one validated frame to an exact PNG path.

    Args:
        filename: Source project (defaults to the active file)
        frame_index: Explicit source frame, 1-based
        output_filename: Output PNG path
        scale: Nearest-neighbor scale factor, 1..64 (default 1)
        png_encoding: PNG encoding: default, auto (smaller indexed), indexed (fails >256 entries).
    """
    filename = prepare_filename(filename)
    validate_export_scale(scale)
    info = await read_sprite_info(filename)
    frames, _ = _select_frames(info, frame_index)
    target = _output_path(output_filename, ".png")
    with _export_directory(target) as directory:
        staged = directory / target.name
        await AsepriteCommand.run_command(["--batch", *_frame_filter(frames), filename,
                                           "--scale", str(scale), "--save-as", str(staged)])
        produced = _generated_images(directory, staged)
        if len(produced) != 1 or _image_size(produced[0]) != (info["width"] * scale, info["height"] * scale):
            raise ToolError("Aseprite returned an invalid single-frame image")
        encoding = apply_png_encoding(produced[0], png_encoding)
        _publish_files([(produced[0], target)])
    return ToolOutput(
        summary=f"Frame {frame_index} exported to {target} at {scale}x{_encoding_suffix([('', encoding)])}",
        data=ExportReceipt(files=[str(target)]),
    )


async def export_spritesheet(*, filename: str = "", output_filename: str,
                            sheet_type: Literal["horizontal", "vertical", "rows", "columns", "packed"] = "horizontal", data_filename: str = "",
                            scale: ExportScale = 1, padding: int = 0, tag_name: str = "",
                            data_format: Literal["json-array", "json-hash"] = "json-array", list_tags: bool = False,
                            png_encoding: PngEncoding = "default") -> ToolOutput[ExportReceipt]:
    """Export a spritesheet and optional Aseprite JSON from this invocation's artifacts.

    Args:
        filename: Source project (defaults to the active file)
        output_filename: Output PNG path
        sheet_type: horizontal, vertical, rows, columns or packed
        data_filename: Optional Aseprite JSON output path
        scale: Nearest-neighbor scale factor, 1..64
        padding: Spacing between frames (default 0)
        tag_name: Restrict the export to an existing tag
        data_format: json-array or json-hash
        list_tags: Include tag metadata in the JSON (default False)
        png_encoding: PNG encoding: default, auto (smaller indexed), indexed (fails >256 entries).
    """
    filename = prepare_filename(filename)
    if sheet_type not in ("horizontal", "vertical", "rows", "columns", "packed"):
        raise ToolError("Unsupported sheet_type")
    validate_export_scale(scale)
    if padding < 0:
        raise ToolError("padding must be >= 0")
    if data_format not in ("json-array", "json-hash"):
        raise ToolError("data_format must be json-array or json-hash")
    info = await read_sprite_info(filename)
    frames, _ = _select_frames(info, tag_name=tag_name)
    target = _output_path(output_filename, ".png")
    data_target = _output_path(data_filename) if data_filename else None
    with _export_directory(target) as directory:
        staged, staged_data = directory / target.name, directory / "sheet-data.json"
        args = ["--batch", *_frame_filter(frames), filename, "--scale", str(scale),
                "--sheet-type", sheet_type, "--shape-padding", str(padding)]
        if data_target:
            args += ["--data", str(staged_data), "--format", data_format]
            if list_tags:
                args.append("--list-tags")
        args += ["--sheet", str(staged)]
        await AsepriteCommand.run_command(args)
        _image_size(staged)
        encoding = apply_png_encoding(staged, png_encoding)
        files = [(staged, target)]
        if data_target:
            _read_sheet_data(staged_data, len(frames))
            files.append((staged_data, data_target))
        _publish_files(files)
    return ToolOutput(
        summary="Sprite sheet exported to " + ", ".join(str(path) for _, path in files)
        + _encoding_suffix([(target.name, encoding)]),
        data=ExportReceipt(files=[str(path) for _, path in files]),
    )


async def export_layers(*, filename: str = "", output_directory: str, include_hidden: bool = False,
                        png_encoding: PngEncoding = "default") -> ToolOutput[ExportReceipt]:
    """Export layers into an exact set of newly generated PNG files.

    Args:
        filename: Source project (defaults to the active file)
        output_directory: Destination directory
        include_hidden: Include hidden layers (default False)
        png_encoding: PNG encoding: default, auto (smaller indexed), indexed (fails >256 entries).
    """
    filename = prepare_filename(filename)
    target = _output_path(output_directory)
    with _export_directory(target / "layers.png") as directory:
        args = ["--batch"] + (["--all-layers"] if include_hidden else [])
        await AsepriteCommand.run_command([*args, "--split-layers", filename,
                                           "--save-as", str(directory / "{layer}.png")])
        produced = sorted(directory.rglob("*.png"))
        if not produced:
            raise ToolError("Aseprite exited successfully but wrote no layer PNG files")
        for path in produced:
            _image_size(path)
        results = [
            (path.relative_to(directory).as_posix(), apply_png_encoding(path, png_encoding)) for path in produced
        ]
        files = [(path, target / path.relative_to(directory)) for path in produced]
        _publish_files(files)
    return ToolOutput(
        summary="Layers exported to " + ", ".join(str(path) for _, path in files) + _encoding_suffix(results),
        data=ExportReceipt(files=[str(path) for _, path in files]),
    )


class GroupSpriteExport(ContractModel):
    layer_name: str = Field(min_length=1, description="Exact direct child name within the container.")
    output_filename: str = Field(min_length=1, description="Destination path ending in .png.")


async def export_group_sprites(
    *,
    filename: str = "",
    container_group: LayerPath,
    targets: Annotated[list[GroupSpriteExport], Field(min_length=1)],
    png_encoding: PngEncoding = "default",
) -> ToolOutput[ExportReceipt]:
    """Export direct children of a group as isolated PNGs cropped to visible pixel bounds.

    Args:
        filename: Single-frame native project, defaulting to the active file.
        container_group: Exact path to the parent group.
        targets: Direct image layers or subgroups and their separate PNG destinations.
        png_encoding: PNG encoding: default, auto (smaller indexed), indexed (fails >256 entries).
    """
    filename = prepare_filename(filename)
    outputs = [_output_path(item.output_filename) for item in targets]
    if any(path.suffix.lower() != ".png" for path in outputs):
        raise ToolError("Group sprite output filenames must end in .png")
    _require_distinct_paths([Path(filename), *outputs])
    with tempfile.TemporaryDirectory(prefix="aseprite-group-export-") as directory:
        staging = Path(directory)
        staged = [staging / f"{index}.png" for index in range(len(outputs))]
        rendered = await run_operation(
            "export_group_sprites",
            {"container_group": container_group, "targets": [
                {"layer_name": item.layer_name, "staged_png": str(png)}
                for item, png in zip(targets, staged, strict=True)
            ]},
            list[tuple[PositiveInt, PositiveInt]], filename=filename,
        )
        if [_image_size(path) for path in staged] != rendered:
            raise ToolError("Aseprite returned invalid group sprite PNGs")
        results = [
            (output.name, apply_png_encoding(path, png_encoding)) for path, output in zip(staged, outputs, strict=True)
        ]
        _publish_files(list(zip(staged, outputs, strict=True)))
    return ToolOutput(
        summary="Exported isolated group sprites" + _encoding_suffix(results),
        data=ExportReceipt(files=[str(path) for path in outputs]),
    )


async def export_tag(*, filename: str = "", tag_name: str, output_filename: str, scale: ExportScale = 1) -> ToolOutput[GifExportReceipt | ExportReceipt]:
    """Export a tag as GIF or numbered PNGs.

    Args:
        filename: Native project, defaults to active.
        tag_name: Animation tag.
        output_filename: GIF or PNG path.
        scale: Nearest-neighbor enlargement, 1..64.
    """
    filename = prepare_filename(filename)
    validate_export_scale(scale)
    info = await read_sprite_info(filename)
    _select_frames(info, tag_name=tag_name)
    target = _output_path(output_filename)
    with _export_directory(target) as directory:
        staged = directory / target.name
        await AsepriteCommand.run_command(["--batch", filename, "--tag", tag_name,
                                           "--scale", str(scale), "--save-as", str(staged)])
        produced = _generated_images(directory, staged)
        files = [(path, target.parent / path.name) for path in produced]
        receipt = _export_receipt(files)
        _publish_files(files)
    return ToolOutput(summary=f"Tag '{tag_name}' exported to " + ", ".join(receipt.files), data=receipt)


def _playback_indices(count: int, direction: str) -> list[int]:
    order = list(range(count))
    if direction in ("reverse", "pingpong_reverse"):
        order.reverse()
    if direction in ("pingpong", "pingpong_reverse"):
        order += order[-2:0:-1]
    return order


class GifPreview(ContractModel):
    output_filename: str = Field(min_length=1, description="Separate preview destination ending in .gif.")
    scale: Annotated[int, Field(ge=2, le=64)] = Field(default=4, description="Integer nearest-neighbor enlargement.")


class GifTarget(ContractModel):
    output_filename: str = Field(min_length=1, description="Original-size destination ending in .gif.")
    preview: GifPreview | None = Field(default=None, description="Optional enlarged, playable GIF preview.")


class SliceGifTarget(GifTarget):
    slice_name: str = Field(min_length=1, description="Exact named slice to crop.")


class GroupGifTarget(GifTarget):
    group_path: LayerPath = Field(description="Exact path to a top-level or nested layer group.")
    slice_name: Annotated[str, Field(min_length=1)] | None = Field(
        default=None, description="Use a named slice instead of the union of the group's visible frame bounds.",
    )


async def export_animation_gifs(
    *,
    filename: str = "",
    targets: Annotated[list[SliceGifTarget | GroupGifTarget], Field(min_length=1)],
    tag_name: str = "",
    start_frame: FrameIndex | None = None,
    end_frame: FrameIndex | None = None,
) -> ToolOutput[AnimationGifExportReceipt]:
    """Export multiple layer groups or named slices from an Aseprite timeline as separate GIFs.

    Args:
        filename: Native source project, defaulting to the active file.
        targets: Exact group paths or named slices, each with its GIF destination and optional enlarged preview.
        tag_name: Existing animation tag, including its playback direction. Mutually exclusive with the frame range.
        start_frame: First source frame, 1-based. Supply both range endpoints, or omit them for the entire timeline.
        end_frame: Last source frame, inclusive.
    """
    if (start_frame is None) != (end_frame is None) or (tag_name and start_frame is not None):
        raise ToolError("Select tag_name or provide both start_frame and end_frame")
    filename = prepare_filename(filename, anchor=False)
    if Path(filename).suffix.lower() not in NATIVE_EXTENSIONS:
        raise ToolError("Animation export requires a native .aseprite or .ase project")
    destinations = [
        (_output_path(target.output_filename), _output_path(target.preview.output_filename) if target.preview else None)
        for target in targets
    ]
    outputs = [path for pair in destinations for path in pair if path is not None]
    for path in outputs:
        if not is_gif(path):
            raise ToolError(f"Animation output must end in .gif: {path}")
    _require_distinct_paths([Path(filename), *outputs])

    info = await read_sprite_info(filename)
    if start_frame is not None and end_frame is not None:
        if not start_frame <= end_frame <= info["frames"]:
            raise ToolError(f"Invalid frame range {start_frame}–{end_frame} for a {info['frames']}-frame sprite")
        frames = list(range(start_frame, end_frame + 1))
    else:
        selected, direction = _select_frames(info, tag_name=tag_name)
        frames = [selected[index] for index in _playback_indices(len(selected), direction)]

    with _export_directory(outputs[0]) as staging:
        files = []
        render_targets = []
        deliveries = []
        for index, (target, (destination, preview_destination)) in enumerate(zip(targets, destinations, strict=True)):
            staged = staging / f"{index}.gif"
            files.append((staged, destination))
            render_target = target.model_dump(include={"group_path", "slice_name"}, exclude_none=True)
            render_target["path"] = str(staged)
            if target.preview is not None:
                staged_preview = staging / f"{index}-preview.gif"
                files.append((staged_preview, preview_destination))
                render_target["preview"] = {"path": str(staged_preview), "scale": target.preview.scale}
            render_targets.append(render_target)
            deliveries.append(AnimationGifDelivery(
                group_path=target.group_path if isinstance(target, GroupGifTarget) else None,
                slice_name=target.slice_name, output_filename=str(destination),
                preview_filename=str(preview_destination) if preview_destination else None,
            ))
        sizes = await run_operation(
            "export_animation_gifs",
            {"frames": frames, "targets": render_targets, "preview_max_pixels": AUTO_PREVIEW_MAX_PIXELS},
            list[tuple[PositiveInt, PositiveInt]], filename=filename,
        )
        artifacts = [read_gif(staged, published_path=path) for staged, path in files]
        if [(gif.width, gif.height) for gif in artifacts] != sizes:
            raise ToolError("Aseprite returned GIFs with unexpected dimensions")
        _publish_files(files)
    receipt = AnimationGifExportReceipt(
        files=[str(path) for path in outputs], gif_artifacts=artifacts, targets=deliveries,
    )
    return ToolOutput(summary="Exported animation GIFs", data=receipt)


async def inspect_gif(*, filename: str) -> ToolOutput[GifArtifact]:
    """Read an exported GIF's encoded dimensions, frame durations, loop and transparency.

    Args:
        filename: Existing .gif file. Read without changing the active project.
    """
    if not is_gif(filename):
        raise ToolError("Specify an existing .gif file")
    artifact = read_gif(Path(prepare_filename(filename, anchor=False)))
    return ToolOutput(summary="GIF metadata", data=artifact)


def _check_static_sidecar(sidecar: Path) -> None:
    advice = "Choose a new output filename, or use emit_mcmeta='always' to replace the metadata."
    try:
        content = sidecar.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        if not sidecar.is_symlink():
            return
        raise ToolError(f"Could not read existing metadata '{sidecar}'. {advice}") from exc
    except (OSError, UnicodeError) as exc:
        raise ToolError(f"Could not read existing metadata '{sidecar}': {exc}. {advice}") from exc
    try:
        metadata = json.loads(content)
    except ValueError as exc:
        raise ToolError(f"Invalid JSON metadata in '{sidecar}': {exc}. {advice}") from exc
    if not isinstance(metadata, dict):
        raise ToolError(f"Expected a JSON object in '{sidecar}'. {advice}")
    if "animation" in metadata:
        raise ToolError(f"Static PNG conflicts with existing animation metadata in '{sidecar}'. {advice}")


async def export_minecraft_texture(*, filename: str = "", output_filename: str,
                                   frame_index: FrameIndex | None = None, tag_name: str = "",
                                   emit_mcmeta: Literal["auto", "always"] = "auto",
                                   png_encoding: PngEncoding = "default") -> ToolOutput[TextureDelivery]:
    """Deliver a Java Edition texture and a temporary 8x review PNG.

    A single frame yields a canvas-sized PNG. Animation uses
    an unpadded vertical strip at the original resolution, with each source
    frame stored once. The mcmeta uses zero-based strip indexes and exact
    game ticks. Animation frame durations must be positive multiples of 50 ms.
    For multi-item sets laid out as named slices on one canvas, inspect
    `create_slice` and `export_slices_to_minecraft` via `search_tools`.

    Args:
        filename: Source native project (defaults to the active file)
        output_filename: Original-resolution game PNG path
        frame_index: Optional single frame, 1-based; mutually exclusive with tag_name
        tag_name: Optional animation tag; otherwise exports the complete timeline
        emit_mcmeta: Auto publishes metadata for animations and preserves existing non-animation metadata for a static PNG. Always also writes empty metadata for a single frame.
        png_encoding: PNG encoding: default, auto (smaller indexed), indexed (fails >256 entries). Applied to the whole strip before publication.

    Returns:
        JSON with png, the mcmeta path published by this call (or null),
        preview_png, preview_scale and source-frame mapping.
        The review PNG expires when this stdio session ends. Animation durations
        must be positive multiples of 50 ms; no timing is silently rounded.
    """
    filename = prepare_filename(filename)
    info = await read_sprite_info(filename)
    frames, direction = _select_frames(info, frame_index, tag_name)
    durations = [info["durations_ms"][frame - 1] for frame in frames]
    metadata = {}
    if len(frames) > 1:
        for source, duration in zip(frames, durations):
            if duration <= 0 or duration % MILLISECONDS_PER_TICK:
                raise ToolError(f"Frame {source} duration {duration} ms is not an exact game tick; use call_tool for set_frame_durations with a positive multiple of 50 ms")
        metadata = {"animation": {
            "width": info["width"], "height": info["height"], "interpolate": False,
            "frames": [{"index": index, "time": durations[index] // MILLISECONDS_PER_TICK}
                       for index in _playback_indices(len(frames), direction)],
        }}
    target = _output_path(output_filename, ".png")
    sidecar = Path(str(target) + ".mcmeta")
    publish_mcmeta = len(frames) > 1 or emit_mcmeta == "always"
    if not publish_mcmeta:
        _check_static_sidecar(sidecar)
    preview = None
    try:
        with _export_directory(target) as directory:
            staged, data = directory / "texture.png", directory / "sheet.json"
            await AsepriteCommand.run_command([
                "--batch", *_frame_filter(frames), filename,
                "--sheet-type", "vertical", "--data", str(data), "--format", "json-array",
                "--sheet", str(staged),
            ])
            expected_size = (info["width"], info["height"] * len(frames))
            if _image_size(staged) != expected_size:
                raise ToolError("Invalid Minecraft strip dimensions")
            sheet = _read_sheet_data(data, len(frames))
            if not isinstance(sheet["frames"], list):
                raise ToolError("Aseprite returned invalid Minecraft frame metadata")
            for index, frame in enumerate(sheet["frames"]):
                rect = {"x": 0, "y": index * info["height"], "w": info["width"], "h": info["height"]}
                if (not isinstance(frame, dict) or frame.get("frame") != rect
                        or frame.get("duration") != durations[index]
                        or frame.get("rotated") is not False or frame.get("trimmed") is not False):
                    raise ToolError("Aseprite returned an invalid Minecraft frame layout or duration")
            encoding = apply_png_encoding(staged, png_encoding)
            files = [(staged, target)]
            if publish_mcmeta:
                staged_sidecar = directory / "texture.png.mcmeta"
                staged_sidecar.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
                files.append((staged_sidecar, sidecar))
            preview = Path(get_review_directory()) / f"{target.stem}-{uuid.uuid4().hex}-8x.png"
            with Image.open(staged) as image:
                image.convert("RGBA").resize(
                    (expected_size[0] * REVIEW_SCALE, expected_size[1] * REVIEW_SCALE),
                    Image.Resampling.NEAREST,
                ).save(preview)
            _image_size(preview)
            _publish_files(files)
    except BaseException:
        if preview is not None:
            preview.unlink(missing_ok=True)
        raise
    return ToolOutput(summary="Export minecraft texture completed" + _encoding_suffix([('', encoding)]), data=TextureDelivery(
        png=str(target), mcmeta=str(sidecar) if publish_mcmeta else None,
        preview_png=str(preview), preview_scale=REVIEW_SCALE, preview_lifetime="session",
        frames=[{"source_frame": source, "index": index, "duration_ms": duration}
                for index, (source, duration) in enumerate(zip(frames, durations, strict=True))],
    ))


class _SliceGeometry(Region):
    name: str
    center: Region | None = None
    pivot: Point | None = None

    @property
    def box(self) -> tuple[int, int, int, int]:
        return self.x, self.y, self.x + self.width, self.y + self.height

    def validate_center(self) -> None:
        center = self.center
        if center is not None and (
            center.x < 0 or center.y < 0
            or center.x + center.width > self.width or center.y + center.height > self.height
        ):
            raise ToolError(f"Slice {self.name!r} has a center outside its bounds")


class _SliceSnapshot(ContractModel):
    size: tuple[PositiveInt, PositiveInt]
    slices: list[_SliceGeometry]


def _validate_slice_names(names: list[str]) -> None:
    if not names:
        raise ToolError("Specify at least one slice name")
    if len(set(names)) != len(names):
        raise ToolError("Slice names must be unique")


async def _snapshot_slices(filename: str, names: list[str], png: Path) -> _SliceSnapshot:
    snapshot = await run_operation("snapshot_slices", {"names": names, "path": str(png)}, _SliceSnapshot,
                                   filename=filename)
    if _image_size(png) != snapshot.size or [item.name for item in snapshot.slices] != names:
        raise ToolError("Aseprite returned an invalid slice snapshot")
    return snapshot


async def export_atlas(
    *,
    filename: str = "",
    output_filename: str,
    data_filename: str,
    slice_names: Annotated[list[str], Field(min_length=1)],
    png_encoding: PngEncoding = "default",
) -> ToolOutput[ExportReceipt]:
    """Export one native GUI atlas as an original-size PNG and a named slice UV manifest.

    Args:
        filename: Single-frame native project (defaults to the active file).
        output_filename: Destination path ending in .png.
        data_filename: Destination manifest path ending in .json.
        slice_names: Unique names of slices to include, with original case.
        png_encoding: PNG encoding: default, auto (smaller indexed), indexed (fails >256 entries). The manifest sha256 is computed on the encoded PNG.
    """
    _validate_slice_names(slice_names)
    png, manifest = _output_path(output_filename), _output_path(data_filename)
    if png.suffix.lower() != ".png" or manifest.suffix.lower() != ".json":
        raise ToolError("Atlas output_filename must end in .png and data_filename in .json")
    filename = prepare_filename(filename)
    _require_distinct_paths([Path(filename), png, manifest])

    with _export_directory(png) as staging:
        staged_png = staging / "atlas.png"
        staged_manifest = staging / "atlas.json"
        snapshot = await _snapshot_slices(filename, slice_names, staged_png)
        encoding = apply_png_encoding(staged_png, png_encoding)
        sprites = {}
        for item in sorted(snapshot.slices, key=lambda item: item.name):
            item.validate_center()
            sprites[item.name] = item.model_dump(exclude={"name"}, exclude_none=True)
        with staged_png.open("rb") as image:
            checksum = file_digest(image, "sha256").hexdigest()
        width, height = snapshot.size
        body = {"schema_version": 1, "width": width, "height": height, "sha256": checksum, "sprites": sprites}
        staged_manifest.write_text(json.dumps(body, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        _publish_files([(staged_png, png), (staged_manifest, manifest)])
    return ToolOutput(
        summary=f"Atlas exported to {png} and {manifest}{_encoding_suffix([(png.name, encoding)])}",
        data=ExportReceipt(files=[str(png), str(manifest)]),
    )


async def export_slices_to_minecraft(
    *,
    filename: str = "",
    output_directory: str,
    slice_names: Annotated[list[str], Field(min_length=1)],
    png_encoding: PngEncoding = "default",
) -> ToolOutput[list[SliceTextureDelivery]]:
    """Deliver static Minecraft Java Edition textures from named native slices.

    Each slice yields an original-size PNG and an empty .png.mcmeta. The
    source must have one frame, and output records follow the requested order.

    Args:
        filename: Source native project, defaulting to the active file.
        output_directory: Destination directory. Relative paths use the workspace.
        slice_names: Unique slice names usable as Java Edition resource file names.
        png_encoding: default keeps the cropped PNGs; auto keeps the smaller lossless indexed PNG per slice; indexed requires lossless indexed PNG per slice and fails above 256 entries.
    """
    _validate_slice_names(slice_names)
    output_root = _output_path(output_directory)
    outputs = []
    for name in slice_names:
        if not re.fullmatch(r"[a-z0-9._-]+", name) or name in (".", "..") or isreserved(f"{name}.png"):
            raise ToolError(f"Invalid slice name for a Minecraft texture file: {name!r}")
        outputs.append((output_root / f"{name}.png", output_root / f"{name}.png.mcmeta"))
    return await _export_slice_textures(prepare_filename(filename), output_root, slice_names, outputs, lambda _: {}, png_encoding)


def _gui_nine_slice(item: _SliceGeometry) -> dict:
    center = item.center
    if center is None:
        raise ToolError(f"Slice {item.name!r} needs a nine-slice center")
    item.validate_center()
    borders = {
        "left": center.x,
        "top": center.y,
        "right": item.width - center.x - center.width,
        "bottom": item.height - center.y - center.height,
    }
    left = borders["left"]
    # The scalar codec requires a positive integer. The object form accepts zero.
    border = left if left > 0 and all(edge == left for edge in borders.values()) else borders
    return {"gui": {"scaling": {"type": "nine_slice", "width": item.width, "height": item.height, "border": border}}}


async def export_minecraft_gui_sprites(
    *,
    filename: str = "",
    output_directory: str,
    targets: Annotated[list[GuiSpriteTarget], Field(min_length=1)],
    png_encoding: PngEncoding = "default",
) -> ToolOutput[list[SliceTextureDelivery]]:
    """Deliver 1× nine-sliced GUI sprites for Minecraft Java Edition 1.20.2 and later.

    Args:
        filename: Single-frame native project, defaulting to the active file.
        output_directory: GUI sprite root, such as assets/minecraft/textures/gui/sprites.
        targets: Exact slice names mapped to lowercase relative resource paths, such as widget/button.
        png_encoding: default keeps the cropped PNGs; auto keeps the smaller lossless indexed PNG per sprite; indexed requires lossless indexed PNG per sprite and fails above 256 entries.
    """
    names = [target.slice_name for target in targets]
    _validate_slice_names(names)
    output_root = _output_path(output_directory).resolve()
    outputs = [target.output_paths(output_root) for target in targets]
    destinations = {path.resolve() for pair in outputs for path in pair}
    for path in destinations:
        if not path.is_relative_to(output_root):
            raise ToolError(f"GUI sprite output is outside its root: {path}")
        if any(parent in destinations for parent in path.parents):
            raise ToolError(f"GUI sprite output conflicts with a destination directory: {path}")
    filename = prepare_filename(filename)
    return await _export_slice_textures(filename, output_root, names, outputs, _gui_nine_slice, png_encoding)


async def _export_slice_textures(
    filename: str,
    output_root: Path,
    slice_names: list[str],
    outputs: list[tuple[Path, Path]],
    build_metadata: Callable[[_SliceGeometry], dict],
    png_encoding: PngEncoding = "default",
) -> ToolOutput[list[SliceTextureDelivery]]:
    _require_distinct_paths([Path(filename), *(path for pair in outputs for path in pair)])

    deliveries = []
    results: list[tuple[str, PngEncodingResult]] = []
    try:
        with tempfile.TemporaryDirectory(prefix="aseprite-slice-export-") as directory:
            staging = Path(directory)
            snapshot = staging / "frame.png"
            metadata = await _snapshot_slices(filename, slice_names, snapshot)
            sidecars = [build_metadata(item) for item in metadata.slices]
            with Image.open(snapshot) as image:
                frame = image.convert("RGBA")
            files = []
            for index, ((png, mcmeta), item, sidecar) in enumerate(zip(outputs, metadata.slices, sidecars, strict=True)):
                staged_png = staging / f"slice-{index}.png"
                staged_mcmeta = staged_png.with_suffix(".png.mcmeta")
                cropped = frame.crop(item.box)
                cropped.save(staged_png)
                results.append((item.name, apply_png_encoding(staged_png, png_encoding)))
                if _image_size(staged_png) != cropped.size:
                    raise ToolError(f"Invalid PNG dimensions for slice {item.name!r}")
                staged_mcmeta.write_text(json.dumps(sidecar, indent=2) + "\n", encoding="utf-8")
                files.extend([(staged_png, png), (staged_mcmeta, mcmeta)])
                deliveries.append({"slice_name": item.name, "png": str(png), "mcmeta": str(mcmeta)})
            _publish_files(files)
    except OSError as exc:
        raise ToolError(f"Could not export slices to '{output_root}': {exc}") from exc
    return ToolOutput(summary="Exported Minecraft textures from slices" + _encoding_suffix(results), data=deliveries)


async def import_image_as_layer(*, filename: str = "", image_path: str, layer_name: LayerRef,
                                frame_index: FrameIndex, x: int = 0, y: int = 0,
                                target_width: PositiveInt | None = None, target_height: PositiveInt | None = None,
                                chroma_key: HexColor | None = None, chroma_tolerance: Byte | None = None,
                                alpha_threshold: Annotated[int, Field(ge=1, le=255)] | None = None,
                                preserve_alpha: bool = True, remove_isolated: bool = False) -> ToolOutput[ImportReceipt]:
    """Import an image into an explicit layer/frame of a native project.

    Args:
        filename: Target project (defaults to the active file)
        image_path: Single-frame 8-bit PNG, BMP or WebP source image
        layer_name: Explicit layer name or group path
        frame_index: Target frame, 1-based
        x: Image left edge, sprite-global
        y: Image top edge, sprite-global
        target_width: Optional output width. Supply both dimensions for nearest-neighbor resizing.
        target_height: Optional output height.
        chroma_key: Optional RGB background color to remove before resizing.
        chroma_tolerance: Maximum channel difference from chroma_key, 0-255. Defaults to exact matching.
        alpha_threshold: Remove pixels with alpha below this value before resizing, 1-255.
        preserve_alpha: Keep the alpha of retained pixels. False makes them opaque and requires alpha_threshold.
        remove_isolated: Run one diagonal-preserving isolated-pixel cleanup pass after other transforms.
    """
    if (target_width is None) != (target_height is None):
        raise ToolError("Provide target_width and target_height together")
    if chroma_tolerance is not None and chroma_key is None:
        raise ToolError("chroma_tolerance requires chroma_key")
    if not preserve_alpha and alpha_threshold is None:
        raise ToolError("preserve_alpha=false requires alpha_threshold")
    key = None
    if chroma_key is not None:
        color = parse_hex_color(chroma_key)
        if color is None or color[3] != 255:
            raise ToolError("chroma_key must be an RGB color")
        key = color[:3]

    filename = prepare_filename(filename)
    image_path = prepare_filename(image_path, anchor=False)
    resize_to = (target_width, target_height) if target_width is not None and target_height is not None else None
    prepared = prepare_import_image(image_path, resize_to=resize_to, key=key,
                                    tolerance=chroma_tolerance or 0, threshold=alpha_threshold,
                                    preserve_alpha=preserve_alpha, remove_isolated=remove_isolated)
    with tempfile.TemporaryDirectory(prefix="aseprite-import-") as staging:
        prepared_path = Path(staging) / "image.png"
        try:
            prepared.image.save(prepared_path)
        except OSError as exc:
            raise ToolError(f"Could not stage the processed import image: {exc}") from exc
        arguments = {
            "image_path": str(prepared_path), "layer_name": layer_name, "frame_index": frame_index,
            "x": x, "y": y,
            "source_format": prepared.source.format, "source_mode": prepared.source.mode,
            "source_bit_depth": prepared.source.bit_depth, "source_width": prepared.source.width,
            "source_height": prepared.source.height, "source_visible": prepared.source.visible_pixels,
            "prepared_visible": prepared.prepared_visible_pixels, "transforms": list(prepared.transforms),
        }
        execution, result = await execute_edit_with_data(
            "import_image_as_layer", arguments, ImportResult, filename=filename,
        )
    receipt = ImportReceipt(
        filename=filename, layer_paths=execution.layer_paths, frame=frame_index, **result.model_dump(),
    )
    return ToolOutput(
        summary=f"Import outcome for {image_path}: {result.outcome}",
        data=receipt,
        next=build_next_steps("import_image_as_layer", data=receipt),
    )
