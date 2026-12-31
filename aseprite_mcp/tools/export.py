"""Native-project exports, exact artifact publication and Java textures."""

import json
import re
import tempfile
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path
from typing import Annotated, Literal

from PIL import Image
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ..core.colors import hex_rgba
from ..core.commands import AsepriteCommand
from ..core.concurrency import Reservation, path_locks, resource_locks
from ..core.contracts import (
    Byte, ContractModel, ExportScale, FrameIndex, HexColor, NextStep, SliceNames,
    LayerPath, LayerRef, NonEmptyStr, NonnegativeInt, Point, PositiveInt, Region, ToolOutput,
)
from ..core.editing import (
    NATIVE_EXTENSIONS, execute_edit_operation, execute_edit_with_data, native_project_path, validate_native_project,
)
from ..core.file_publication import (
    FileCondition, FileReplacement, check_paths, input_file, observe_target, publish_files,
)
from ..core.gif import is_gif, read_gif
from ..core.inspection import read_sprite_info, select_frames
from ..core.minecraft.block import TEMPLATES, BlockTemplate, load_block
from ..core.minecraft.block_export import BlockExportReceipt, deliver_block
from ..core.minecraft.custom_block import Bindings, Elements, ModelPreset, UVDetail
from ..core.minecraft.custom_block_export import ModLoader, ModelExportReceipt, StateMode, deliver_model
from ..core.minecraft.geometry import HorizontalFacing, UVMode
from ..core.minecraft.model_spec import ModelRequest
from ..core.minecraft.resources import GuiTargets, ResourceNames, parse_block_id
from ..core.minecraft.plant import AgeRange, PlantModelName, build_plant_model
from ..core.minecraft.plant_export import PlantExportReceipt, deliver_plant
from ..core.static_delivery import Overwrite, StaticDelivery, TextureOverwrite
from ..core.static_textures import PngNames, StaticReceipt, TextureSource, composite_frames, frame_sources, texture_targets
from ..core.minecraft.texture import (
    MILLISECONDS_PER_TICK, SliceDelivery, TextureDelivery, build_animation_metadata, read_strip_metadata,
)
from ..core.minecraft.version import DEFAULT_MINECRAFT_VERSION, resolve_minecraft_version
from ..core.operations import run_operation
from ..core.playback import playback_indices
from ..core.png_encoding import PngEncoding, PngEncodingResult, apply_png_encoding, describe_png_encoding
from ..core.sheets import AUTO_PREVIEW_MAX_PIXELS
from ..core.raster_import import prepare_import_image
from ..core.results import (
    AnimationGifDelivery, AnimationGifExportReceipt, ExportReceipt, GifArtifact, GifExportReceipt,
    ImportReceipt, ImportResult, SliceProjectReceipt,
)
from ..core.sheet_metadata import read_sheet_metadata
from ..core.state import prepare_filename
from ..core.workflow import edit_target_step, export_frame_step, next_step, safe_next


def _copy_sprite_next(copied: str) -> list[NextStep]:
    return [
        next_step("review_frame", when="inspect the copied project",
                  args={"filename": copied, "frame_index": 1, "grid_mode": "none"}),
        edit_target_step(copied, 1, None),
    ]


def _slice_project_next(filename: str) -> list[NextStep]:
    return [
        next_step(
            "review_frame",
            when="inspect the extracted layered project",
            args={"filename": filename, "frame_index": 1, "preview_scale": "auto", "grid_mode": "none"},
        ),
        export_frame_step(filename, 1),
    ]


def _inspect_gif_next(filename: str) -> list[NextStep]:
    return [next_step("review_contact_sheet", when="preview decoded GIF frames", args={"filenames": [filename]})]


def _import_layer_next(receipt: ImportReceipt) -> list[NextStep]:
    if receipt.overlap is None or not receipt.target.has_cel:
        return []
    return [next_step(
        "review_frame",
        when="preview the imported layer pixels in the canvas overlap",
        args={
            "filename": receipt.filename,
            "frame_index": receipt.target.frame_index,
            "region": receipt.overlap.region.model_dump(),
            "layer_name": receipt.target.layer_path,
            "preview_mode": "layer",
            "preview_scale": "auto",
            "grid_mode": "none",
        },
    )]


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


def _encoding_suffix(results: list[tuple[str, PngEncodingResult]]) -> str:
    notes = []
    for label, result in results:
        note = describe_png_encoding(result)
        if note:
            notes.append(f"{label}: {note}" if label else note)
    return f" ({'; '.join(notes)})" if notes else ""


def _frame_filter(frames: list[int]) -> list[str]:
    return ["--frame-range", f"{frames[0] - 1},{frames[-1] - 1}"]


def _export_receipt(produced: list[Path], destinations: list[Path]) -> ExportReceipt | GifExportReceipt:
    filenames = [str(path) for path in destinations]
    gifs = [
        read_gif(path, published_path=target)
        for path, target in zip(produced, destinations, strict=True) if is_gif(target)
    ]
    if gifs:
        return GifExportReceipt(files=filenames, gif_artifacts=gifs)
    return ExportReceipt(files=filenames)


@dataclass(frozen=True, slots=True)
class _ExportSource:
    source: str
    condition: FileCondition


def _export_source(filename: str, writes: list[Path], *, anchor: bool = True):
    async def prepare(locks: Reservation):
        source = locks.source(filename, anchor=anchor)
        locks.reserve(writes=writes)
        return _ExportSource(source, input_file(Path(source), role="filename"))

    return resource_locks.prepare(prepare)


async def _publish_generated(
    files: list[tuple[Path, Path, str]], inputs: list[FileCondition],
) -> list[FileReplacement]:
    targets = [path for _, path, _ in files]
    async with resource_locks.acquire(path_locks(writes=targets)):
        replacements = [
            FileReplacement(source, observe_target(path, role)) for source, path, role in files
        ]
        publish_files(replacements, inputs=inputs)
    return replacements


async def _export_images(
    filename: str, target: Path, *, tag_name: str | None = None, scale: int = 1,
) -> ExportReceipt | GifExportReceipt:
    fixed = [target] if is_gif(target) or target.suffix.lower() in NATIVE_EXTENSIONS else []
    with ExitStack() as staging:
        async with _export_source(filename, fixed) as export_source:
            source = export_source.source
            targets = [observe_target(path, role="output_filename") for path in fixed]
            check_paths([export_source.condition], targets)
            args = ["--batch", source]
            if tag_name is not None:
                select_frames(await read_sprite_info(source), tag_name=tag_name)
                args.extend(["--tag", tag_name, "--scale", str(scale)])
            directory = staging.enter_context(_export_directory(target))
            staged = directory / target.name
            await AsepriteCommand.run_command([*args, "--save-as", str(staged)])
            produced = _generated_images(directory, staged)
            destinations = [target.parent / path.name for path in produced]
            receipt = _export_receipt(produced, destinations)
            if destinations == fixed:
                files = [FileReplacement(produced[0], targets[0])]
                publish_files(files, inputs=[export_source.condition])
                return receipt

        # Numbered outputs are only known after rendering. Wait without holding the source.
        await _publish_generated(
            [
                (path, destination, f"output_filename[{index}]")
                for index, (path, destination) in enumerate(zip(produced, destinations, strict=True))
            ],
            [export_source.condition],
        )
        return receipt

async def export_sprite(*, filename: str = "", output_filename: NonEmptyStr, format: str = "png") -> ToolOutput[GifExportReceipt | ExportReceipt]:
    """Export the sprite as GIF or still images.

    Args:
        filename: Native project, defaults to active.
        output_filename: Destination. Still sequences are numbered.
        format: Output format, e.g. png or gif.
    """
    target = _output_path(output_filename, "." + format.lower())
    receipt = await _export_images(filename, target)
    return ToolOutput(summary="Sprite exported to " + ", ".join(receipt.files), data=receipt)


async def copy_sprite(*, filename: str = "", output_filename: NonEmptyStr, overwrite: bool = False) -> ToolOutput[ExportReceipt]:
    """Copy a native project, preserving layers, groups, frames, tags and slices.

    Args:
        filename: Source project (defaults to the active file)
        output_filename: New native project path
        overwrite: Replace an existing destination (default False)
    """
    target = native_project_path(str(_output_path(output_filename)))
    async with _export_source(filename, [Path(target)]) as export_source:
        source = export_source.source
        destination = observe_target(Path(target), role="output_filename", overwrite=overwrite)
        same_file = destination.version is not None and (
            destination.key == export_source.condition.key
            or destination.version.identity == export_source.condition.version.identity
        )
        if same_file:
            receipt = ExportReceipt(files=[str(target)])
            return ToolOutput(summary=f"Sprite already at {target}", data=receipt, next=safe_next(_copy_sprite_next, str(target)))
        await execute_edit_operation(
            "copy_sprite", {}, source, destination=destination, inputs=[export_source.condition],
        )
    receipt = ExportReceipt(files=[str(target)])
    return ToolOutput(summary=f"Sprite copied to {target}", data=receipt, next=safe_next(_copy_sprite_next, str(target)))


class _SliceProjectData(ContractModel):
    slice_name: str
    source_bounds: Region
    width: int
    height: int
    palette_copied: bool
    verified_composite: bool
    renamed_layers: dict[str, str] = Field(default_factory=dict)


async def export_slice_project(
    *,
    filename: str = "",
    slice_name: NonEmptyStr,
    layer_group: LayerRef,
    output_filename: NonEmptyStr,
    layer_rename: dict[NonEmptyStr, NonEmptyStr] | None = None,
    preserve_group_root: bool = False,
    copy_palette: bool = True,
    verify_composite: bool = True,
    overwrite: bool = False,
) -> ToolOutput[SliceProjectReceipt]:
    """Extract one named slice and layer group into a standalone layered RGB .aseprite/.ase project.

    Preserves the full slice frame (including transparent padding) and translates
    clipped layer cels to local origin (0, 0). Publishes atomically after
    verifying the extracted composite and native project header. Leaves the
    session active file unchanged.

    Args:
        filename: Single-frame RGB source project (defaults to active).
        slice_name: Exact unique slice name inside the source canvas.
        layer_group: Exact group name or path segments to extract.
        output_filename: Destination .aseprite or .ase path (must differ from source).
        layer_rename: Optional map of relative path within layer_group (e.g. 'stems' or 'sub/leaf') to new non-blank name.
        preserve_group_root: Keep the outer layer_group wrapper in the output (default False lifts direct children to top level).
        copy_palette: Copy the source sprite's stored palette (default True).
        verify_composite: Verify pixel-for-pixel composite match within the slice before saving (default True).
        overwrite: Replace an existing destination after validation succeeds (default False).
    """
    target = native_project_path(str(_output_path(output_filename)))
    if layer_rename is not None:
        for key, value in layer_rename.items():
            if not value.strip():
                raise ToolError(f"Renamed layer name cannot be blank for {key!r}")

    async with _export_source(filename, [Path(target)], anchor=False) as project:
        source = project.source
        destination = observe_target(Path(target), "output_filename", overwrite=overwrite)
        execution, extracted = await execute_edit_with_data(
            "export_slice_project",
            {
                "slice_name": slice_name,
                "layer_group": layer_group,
                "layer_rename": layer_rename,
                "preserve_group_root": preserve_group_root,
                "copy_palette": copy_palette,
                "verify_composite": verify_composite,
            },
            _SliceProjectData,
            filename=source,
            destination=destination, inputs=[project.condition],
        )
    receipt = SliceProjectReceipt(
        filename=target,
        source_filename=source,
        layer_paths=execution.layer_paths,
        frame=1,
        **extracted.model_dump(),
    )
    return ToolOutput(
        summary=f"Extracted slice '{slice_name}' ({extracted.width}x{extracted.height}) to {target}",
        data=receipt,
        next=safe_next(_slice_project_next, target),
    )


async def export_frame(*, filename: str = "", frame_index: FrameIndex, output_filename: NonEmptyStr, scale: ExportScale = 1,
                       png_encoding: PngEncoding = "default") -> ToolOutput[ExportReceipt]:
    """Write one approved frame to PNG. For texture preflight use export_minecraft_texture or export_static_textures.

    Args:
        filename: Source project (defaults to the active file)
        frame_index: Explicit source frame, 1-based
        output_filename: Output PNG path
        scale: Nearest-neighbor scale factor, 1..64 (default 1)
        png_encoding: PNG encoding: default, auto (smaller indexed), indexed (fails >256 entries).
    """
    target = _output_path(output_filename, ".png")
    async with _export_source(filename, [target]) as export_source:
        source = export_source.source
        destination = observe_target(target, role="output_filename")
        check_paths([export_source.condition], [destination])
        info = await read_sprite_info(source)
        frames, _ = select_frames(info, frame_index)
        with _export_directory(target) as directory:
            staged = directory / target.name
            await AsepriteCommand.run_command(["--batch", *_frame_filter(frames), source,
                                               "--scale", str(scale), "--save-as", str(staged)])
            produced = _generated_images(directory, staged)
            if len(produced) != 1 or _image_size(produced[0]) != (info["width"] * scale, info["height"] * scale):
                raise ToolError("Aseprite returned an invalid single-frame image")
            encoding = apply_png_encoding(produced[0], png_encoding)
            publish_files([FileReplacement(produced[0], destination)], inputs=[export_source.condition])
    return ToolOutput(
        summary=f"Frame {frame_index} exported to {target} at {scale}x{_encoding_suffix([('', encoding)])}",
        data=ExportReceipt(files=[str(target)]),
    )


async def export_spritesheet(*, filename: str = "", output_filename: NonEmptyStr,
                            sheet_type: Literal["horizontal", "vertical", "rows", "columns", "packed"] = "horizontal", data_filename: str = "",
                            scale: ExportScale = 1, padding: NonnegativeInt = 0, tag_name: str = "",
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
    target = _output_path(output_filename, ".png")
    data_target = _output_path(data_filename) if data_filename else None
    outputs = [target, data_target] if data_target else [target]
    async with _export_source(filename, outputs) as export_source:
        source = export_source.source
        roles = ["output_filename", "data_filename"] if data_target else ["output_filename"]
        conditions = [observe_target(path, role=role) for path, role in zip(outputs, roles, strict=True)]
        check_paths([export_source.condition], conditions)
        info = await read_sprite_info(source)
        frames, _ = select_frames(info, tag_name=tag_name)
        with _export_directory(target) as directory:
            staged, staged_data = directory / target.name, directory / "sheet-data.json"
            args = ["--batch", *_frame_filter(frames), source, "--scale", str(scale),
                    "--sheet-type", sheet_type, "--shape-padding", str(padding)]
            if data_target:
                args += ["--data", str(staged_data), "--format", data_format]
                if list_tags:
                    args.append("--list-tags")
            args += ["--sheet", str(staged)]
            await AsepriteCommand.run_command(args)
            _image_size(staged)
            encoding = apply_png_encoding(staged, png_encoding)
            files = [FileReplacement(staged, conditions[0])]
            if data_target:
                read_sheet_metadata(staged_data, len(frames))
                files.append(FileReplacement(staged_data, conditions[1]))
            publish_files(files, inputs=[export_source.condition])
    return ToolOutput(
        summary="Sprite sheet exported to " + ", ".join(str(item.target.path) for item in files)
        + _encoding_suffix([(target.name, encoding)]),
        data=ExportReceipt(files=[str(item.target.path) for item in files]),
    )


async def export_layers(*, filename: str = "", output_directory: NonEmptyStr, include_hidden: bool = False,
                        png_encoding: PngEncoding = "default") -> ToolOutput[ExportReceipt]:
    """Export layers into an exact set of newly generated PNG files.

    Args:
        filename: Source project (defaults to the active file)
        output_directory: Destination directory
        include_hidden: Include hidden layers (default False)
        png_encoding: PNG encoding: default, auto (smaller indexed), indexed (fails >256 entries).
    """
    target = _output_path(output_directory)
    with ExitStack() as staging:
        async with _export_source(filename, []) as export_source:
            source = export_source.source
            directory = staging.enter_context(_export_directory(target / "layers.png"))
            args = ["--batch"] + (["--all-layers"] if include_hidden else [])
            await AsepriteCommand.run_command([*args, "--split-layers", source,
                                               "--save-as", str(directory / "{layer}.png")])
        produced = sorted(directory.rglob("*.png"))
        if not produced:
            raise ToolError("Aseprite exited successfully but wrote no layer PNG files")
        for path in produced:
            _image_size(path)
        results = [
            (path.relative_to(directory).as_posix(), apply_png_encoding(path, png_encoding)) for path in produced
        ]
        files = await _publish_generated(
            [
                (path, target / path.relative_to(directory), f"output_directory[{path.relative_to(directory).as_posix()}]")
                for path in produced
            ],
            [export_source.condition],
        )
    return ToolOutput(
        summary="Layers exported to " + ", ".join(str(item.target.path) for item in files) + _encoding_suffix(results),
        data=ExportReceipt(files=[str(item.target.path) for item in files]),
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
    outputs = [_output_path(item.output_filename) for item in targets]
    if any(path.suffix.lower() != ".png" for path in outputs):
        raise ToolError("Group sprite output filenames must end in .png")
    async with _export_source(filename, outputs) as export_source:
        source = export_source.source
        conditions = [
            observe_target(path, role=f"targets[{index}].output_filename")
            for index, path in enumerate(outputs)
        ]
        check_paths([export_source.condition], conditions)
        with tempfile.TemporaryDirectory(prefix="aseprite-group-export-") as directory:
            staging = Path(directory)
            staged = [staging / f"{index}.png" for index in range(len(outputs))]
            rendered = await run_operation(
                "export_group_sprites",
                {"container_group": container_group, "targets": [
                    {"layer_name": item.layer_name, "staged_png": str(png)}
                    for item, png in zip(targets, staged, strict=True)
                ]},
                list[tuple[PositiveInt, PositiveInt]], filename=source,
            )
            if [_image_size(path) for path in staged] != rendered:
                raise ToolError("Aseprite returned invalid group sprite PNGs")
            results = [
                (output.name, apply_png_encoding(path, png_encoding)) for path, output in zip(staged, outputs, strict=True)
            ]
            publish_files(
                [FileReplacement(path, condition) for path, condition in zip(staged, conditions, strict=True)],
                inputs=[export_source.condition],
            )
    return ToolOutput(
        summary="Exported isolated group sprites" + _encoding_suffix(results),
        data=ExportReceipt(files=[str(path) for path in outputs]),
    )


async def export_tag(
    *, filename: str = "", tag_name: NonEmptyStr, output_filename: NonEmptyStr, scale: ExportScale = 1,
) -> ToolOutput[GifExportReceipt | ExportReceipt]:
    """Export a tag as GIF or numbered PNGs.

    Args:
        filename: Native project, defaults to active.
        tag_name: Animation tag.
        output_filename: GIF or PNG path.
        scale: Nearest-neighbor enlargement, 1..64.
    """
    target = _output_path(output_filename)
    receipt = await _export_images(filename, target, tag_name=tag_name, scale=scale)
    return ToolOutput(summary=f"Tag '{tag_name}' exported to " + ", ".join(receipt.files), data=receipt)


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
        tag_name: Existing animation tag, including its playback direction. Empty selects no tag.
        start_frame: First source frame, 1-based. Supply both range endpoints, or omit them for the entire timeline.
        end_frame: Last source frame, inclusive.
    """
    if (start_frame is None) != (end_frame is None):
        raise ToolError("Provide both start_frame and end_frame")
    destinations = [
        (_output_path(target.output_filename), _output_path(target.preview.output_filename) if target.preview else None)
        for target in targets
    ]
    outputs = [path for pair in destinations for path in pair if path is not None]
    for path in outputs:
        if not is_gif(path):
            raise ToolError(f"Animation output must end in .gif: {path}")

    async with _export_source(filename, outputs, anchor=False) as export_source:
        source = export_source.source
        if Path(source).suffix.lower() not in NATIVE_EXTENSIONS:
            raise ToolError("Animation export requires a native .aseprite or .ase project")
        output_roles = []
        for index, (_, preview_destination) in enumerate(destinations):
            output_roles.append(f"targets[{index}].output_filename")
            if preview_destination is not None:
                output_roles.append(f"targets[{index}].preview.output_filename")
        conditions = [
            observe_target(path, role=role)
            for path, role in zip(outputs, output_roles, strict=True)
        ]
        check_paths([export_source.condition], conditions)

        info = await read_sprite_info(source)
        if start_frame is not None and end_frame is not None:
            if not start_frame <= end_frame <= info["frames"]:
                raise ToolError(f"Invalid frame range {start_frame}–{end_frame} for a {info['frames']}-frame sprite")
            frames = list(range(start_frame, end_frame + 1))
        else:
            selected, direction = select_frames(info, tag_name=tag_name)
            frames = [selected[index] for index in playback_indices(len(selected), direction)]

        with _export_directory(outputs[0]) as staging:
            files = []
            render_targets = []
            deliveries = []
            condition_by_path = {condition.path: condition for condition in conditions}
            for index, (target, (destination, preview_destination)) in enumerate(zip(targets, destinations, strict=True)):
                staged = staging / f"{index}.gif"
                files.append(FileReplacement(staged, condition_by_path[destination]))
                render_target = target.model_dump(include={"group_path", "slice_name"}, exclude_none=True)
                render_target["path"] = str(staged)
                if target.preview is not None:
                    staged_preview = staging / f"{index}-preview.gif"
                    assert preview_destination is not None
                    files.append(FileReplacement(staged_preview, condition_by_path[preview_destination]))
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
                list[tuple[PositiveInt, PositiveInt]], filename=source,
            )
            artifacts = [read_gif(item.source, published_path=item.target.path) for item in files]
            if [(gif.width, gif.height) for gif in artifacts] != sizes:
                raise ToolError("Aseprite returned GIFs with unexpected dimensions")
            publish_files(files, inputs=[export_source.condition])
    receipt = AnimationGifExportReceipt(
        files=[str(path) for path in outputs], gif_artifacts=artifacts, targets=deliveries,
    )
    return ToolOutput(summary="Exported animation GIFs", data=receipt)


async def inspect_gif(*, filename: NonEmptyStr) -> ToolOutput[GifArtifact]:
    """Read an exported GIF's encoded dimensions, frame durations, loop and transparency.

    Args:
        filename: Existing .gif file. Read without changing the active project.
    """
    if not is_gif(filename):
        raise ToolError("Specify an existing .gif file")
    artifact = read_gif(Path(prepare_filename(filename, anchor=False)))
    return ToolOutput(summary="GIF metadata", data=artifact, next=safe_next(_inspect_gif_next, artifact.filename))


async def export_minecraft_texture(
    *, filename: str = "", output_filename: NonEmptyStr, frame_index: FrameIndex | None = None,
    tag_name: str = "", emit_mcmeta: Literal["auto", "always"] = "auto",
    png_encoding: PngEncoding = "default", dry_run: bool = False, overwrite: Overwrite = "textures",
) -> ToolOutput[TextureDelivery]:
    """Export a Java texture or an unpadded vertical animation strip with exact game ticks.

    Args:
        filename: Native source project. Defaults to active.
        output_filename: Original-resolution PNG path.
        frame_index: Single frame, starting at 1.
        tag_name: Animation tag. Omit both selectors for the complete timeline.
        emit_mcmeta: Animations include timing metadata. For a single frame, auto preserves compatible metadata and always plans an empty object.
        png_encoding: default, auto for smaller lossless output, or indexed for at most 256 entries.
        dry_run: Report changes[].status (created, modified, unchanged or conflict) without publishing.
        overwrite: none protects existing files, textures allows PNG changes, all also allows metadata changes.
    """
    target = _output_path(output_filename, ".png")
    sidecar = Path(str(target) + ".mcmeta")

    async def prepare(locks: Reservation):
        source = locks.source(filename)
        project = input_file(Path(source), "filename")
        info = await read_sprite_info(source)
        frames, direction = select_frames(info, frame_index, tag_name)
        publish_mcmeta = len(frames) > 1 or emit_mcmeta == "always"
        paths = [target, sidecar] if publish_mcmeta else [target]
        delivery = StaticDelivery(locks, target.parent, paths, inputs=[project], dry_run=dry_run)
        return source, info, frames, direction, publish_mcmeta, delivery

    async with resource_locks.prepare(prepare) as (source, info, frames, direction, publish_mcmeta, delivery):
        durations = [info["durations_ms"][frame - 1] for frame in frames]
        metadata = {}
        if len(frames) > 1:
            for frame, duration in zip(frames, durations):
                if duration <= 0 or duration % MILLISECONDS_PER_TICK:
                    raise ToolError(f"Frame {frame} duration {duration} ms is not an exact game tick; use call_tool for set_frame_durations with a positive multiple of 50 ms")
            metadata = build_animation_metadata(info["width"], info["height"], durations, direction)
        with tempfile.TemporaryDirectory(prefix="aseprite-strip-") as work:
            staged, data = Path(work) / "texture.png", Path(work) / "sheet.json"
            await AsepriteCommand.run_command([
                "--batch", *_frame_filter(frames), source,
                "--sheet-type", "vertical", "--data", str(data), "--format", "json-array",
                "--sheet", str(staged),
            ])
            expected_size = (info["width"], info["height"] * len(frames))
            if _image_size(staged) != expected_size:
                raise ToolError("Invalid Minecraft strip dimensions")
            read_strip_metadata(data, info["width"], info["height"], durations)
            with Image.open(staged) as image:
                pixels = image.convert("RGBA")
        publication = delivery.publish(
            [pixels, metadata] if publish_mcmeta else [pixels], overwrite=overwrite, png_encoding=png_encoding,
        )
    receipt = TextureDelivery(
        **publication.model_dump(), png=str(target), mcmeta=str(sidecar) if publish_mcmeta else None,
        frames=[{"source_frame": source, "index": index, "duration_ms": duration}
                for index, (source, duration) in enumerate(zip(frames, durations, strict=True))],
    )
    return ToolOutput(summary=receipt.summary(), data=receipt)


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


async def _snapshot_slices(filename: str, names: list[str], png: Path) -> _SliceSnapshot:
    snapshot = await run_operation("snapshot_slices", {"names": names, "path": str(png)}, _SliceSnapshot,
                                   filename=filename)
    if _image_size(png) != snapshot.size or [item.name for item in snapshot.slices] != names:
        raise ToolError("Aseprite returned an invalid slice snapshot")
    return snapshot


async def _slice_images(filename: str, names: list[str]) -> tuple[list[_SliceGeometry], list[Image.Image]]:
    with tempfile.TemporaryDirectory(prefix="aseprite-slices-") as directory:
        png = Path(directory) / "canvas.png"
        snapshot = await _snapshot_slices(filename, names, png)
        with Image.open(png) as canvas:
            frame = canvas.convert("RGBA")
            return snapshot.slices, [frame.crop(item.box) for item in snapshot.slices]


async def export_static_textures(
    *, filename: str = "", output_directory: NonEmptyStr,
    filename_pattern: NonEmptyStr | None = None,
    filenames: PngNames | None = None,
    frame_index: FrameIndex | None = None,
    frame_indices: Annotated[list[FrameIndex], Field(min_length=1)] | None = None,
    tag_name: str = "",
    slice_names: SliceNames | None = None,
    block_template: BlockTemplate | None = None,
    dry_run: bool = False, overwrite: TextureOverwrite = "none", png_encoding: PngEncoding = "default",
) -> ToolOutput[StaticReceipt]:
    """Publish independent full-size static PNGs. Preserve models, states and sidecars.

    Args:
        filename: Native source project, defaults to active.
        output_directory: Texture directory itself.
        filename_pattern: PNG leaf name with {stem}, {frame_index}, {stage_index:02d} or {slice_name}.
        filenames: Explicit PNG names in source order instead of a pattern.
        frame_index: Single 1-based frame. Its selected stage index is zero.
        frame_indices: Source frames in the requested order.
        tag_name: Left-to-right tag frames. Omit all selectors for the timeline.
        slice_names: Ordered fixed slices in a single-frame project.
        block_template: Isolate each matching block group before cropping. Defaults to all template slots.
        dry_run: Report changes[].status (created, modified, unchanged or conflict) without publishing.
        overwrite: none protects existing pixels. textures allows changed PNGs.
        png_encoding: default, auto for smaller lossless output, or indexed for at most 256 entries.
    """
    root = _output_path(output_directory)
    findings = []
    names = slice_names
    if block_template is not None:
        slots = TEMPLATES[block_template].origins
        names = list(slots) if slice_names is None else slice_names
        for name in names:
            if name not in slots:
                raise ToolError(f"Unknown slot {name!r} for {block_template}")

    async def prepare(locks: Reservation):
        source = locks.source(filename)
        native_project_path(source)
        project = input_file(Path(source), "filename")
        selected = [frame_index] if frame_index is not None else frame_indices
        if names is not None:
            sources = [TextureSource(slice_name=name) for name in names]
        else:
            if selected is None:
                selected, _ = select_frames(await read_sprite_info(source), tag_name=tag_name)
            sources = frame_sources(selected)

        targets = texture_targets(sources, Path(source).stem, root, filename_pattern, filenames)
        delivery = StaticDelivery(locks, root, [Path(t.png) for t in targets], inputs=[project], dry_run=dry_run)
        return project, selected, targets, delivery

    async with resource_locks.prepare(prepare) as (project, selected, targets, delivery):
        source = str(project.path)
        if block_template is not None:
            block = await load_block(project, block_template)
            images = [block.images[name] for name in names]
            findings = [d for d in block.diagnostics if d.slot in names]
        elif names is not None:
            _, images = await _slice_images(source, names)
        else:
            _, images = await composite_frames(source, frame_indices=selected)
        publication = delivery.publish(images, overwrite=overwrite, png_encoding=png_encoding)
    receipt = StaticReceipt(filename=source, textures=targets, diagnostics=findings, **publication.model_dump())
    warnings = sum(item.level == "warning" for item in findings)
    return ToolOutput(summary=f"{publication.summary()}, {warnings} warning(s)", data=receipt)


async def export_atlas(
    *,
    filename: str = "",
    output_filename: NonEmptyStr,
    data_filename: NonEmptyStr,
    slice_names: SliceNames,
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
    png, manifest = _output_path(output_filename), _output_path(data_filename)
    if png.suffix.lower() != ".png" or manifest.suffix.lower() != ".json":
        raise ToolError("Atlas output_filename must end in .png and data_filename in .json")
    async with _export_source(filename, [png, manifest]) as export_source:
        source = export_source.source
        conditions = [
            observe_target(png, role="output_filename"),
            observe_target(manifest, role="data_filename"),
        ]
        check_paths([export_source.condition], conditions)

        with _export_directory(png) as staging:
            staged_png = staging / "atlas.png"
            staged_manifest = staging / "atlas.json"
            snapshot = await _snapshot_slices(source, slice_names, staged_png)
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
            publish_files(
                [FileReplacement(staged_png, conditions[0]), FileReplacement(staged_manifest, conditions[1])],
                inputs=[export_source.condition],
            )
    return ToolOutput(
        summary=f"Atlas exported to {png} and {manifest}{_encoding_suffix([(png.name, encoding)])}",
        data=ExportReceipt(files=[str(png), str(manifest)]),
    )


async def export_slices_to_minecraft(
    *, filename: str = "", output_directory: NonEmptyStr, slice_names: ResourceNames,
    emit_mcmeta: Literal["always", "auto"] = "always", png_encoding: PngEncoding = "default",
    dry_run: bool = False, overwrite: Overwrite = "textures",
) -> ToolOutput[SliceDelivery]:
    """Use each slice name as a Java texture name and optionally generate empty metadata.

    Args:
        filename: Single-frame native project. Defaults to active.
        output_directory: Texture directory.
        slice_names: Ordered lowercase Minecraft resource names.
        emit_mcmeta: always plans an empty .png.mcmeta per slice. auto preserves compatible sidecars.
        png_encoding: default, auto for smaller lossless output, or indexed for at most 256 entries.
        dry_run: Compare targets without publishing.
        overwrite: none protects existing files, textures allows PNG changes, all also allows metadata changes.
    """
    root = _output_path(output_directory)
    outputs = [root / f"{name}.png" for name in slice_names]
    return await _export_slice_textures(
        filename, root, slice_names, outputs,
        metadata=(lambda _: {}) if emit_mcmeta == "always" else None,
        png_encoding=png_encoding, dry_run=dry_run, overwrite=overwrite,
    )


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
    *, filename: str = "", output_directory: NonEmptyStr,
    targets: GuiTargets,
    minecraft_version: str = DEFAULT_MINECRAFT_VERSION, png_encoding: PngEncoding = "default",
    dry_run: bool = False, overwrite: Overwrite = "textures",
) -> ToolOutput[SliceDelivery]:
    """Export GUI sprite PNGs with nine-slice scaling metadata.

    Args:
        filename: Single-frame native project. Defaults to active.
        output_directory: GUI sprite root, such as assets/minecraft/textures/gui/sprites.
        targets: Unique slice names mapped to lowercase relative paths such as widget/button.
        minecraft_version: Verified Java Edition release supporting GUI sprites (1.20.2+).
        png_encoding: default, auto for smaller lossless output, or indexed for at most 256 entries.
        dry_run: Compare targets without publishing.
        overwrite: none protects existing files, textures allows PNG changes, all also allows metadata changes.
    """
    resolve_minecraft_version(minecraft_version, feature="gui")
    root = _output_path(output_directory)
    names = [target.slice_name for target in targets]
    outputs = [target.png_path(root) for target in targets]
    return await _export_slice_textures(
        filename, root, names, outputs, metadata=_gui_nine_slice,
        png_encoding=png_encoding, dry_run=dry_run, overwrite=overwrite,
    )


async def _export_slice_textures(
    filename: str, root: Path, names: list[str], outputs: list[Path], *,
    metadata: Callable[[_SliceGeometry], dict] | None, png_encoding: PngEncoding,
    dry_run: bool, overwrite: Overwrite,
) -> ToolOutput[SliceDelivery]:
    paths = []
    textures = []
    for name, png in zip(names, outputs, strict=True):
        paths.append(png)
        sidecar = None
        if metadata is not None:
            sidecar = png.with_suffix(".png.mcmeta")
            paths.append(sidecar)
        textures.append({"slice_name": name, "png": str(png), "mcmeta": str(sidecar) if sidecar else None})

    async def prepare(locks: Reservation):
        source = locks.source(filename)
        project = input_file(Path(source), "filename")
        return source, StaticDelivery(locks, root, paths, inputs=[project], dry_run=dry_run)

    async with resource_locks.prepare(prepare) as (source, delivery):
        slices, images = await _slice_images(source, names)
        contents = []
        for item, image in zip(slices, images, strict=True):
            contents.append(image)
            if metadata is not None:
                contents.append(metadata(item))
        publication = delivery.publish(contents, overwrite=overwrite, png_encoding=png_encoding)
    receipt = SliceDelivery(textures=textures, **publication.model_dump())
    return ToolOutput(summary=receipt.summary(), data=receipt)


async def export_minecraft_model(
    *, filename: str = "", block_id: NonEmptyStr, output_directory: NonEmptyStr,
    preset: ModelPreset | None = None, elements: Elements | None = None, textures: Bindings | None = None,
    uv_mode: UVMode | None = None, minecraft_version: str | None = None,
    front_facing: HorizontalFacing | None = None,
    mod_loader: ModLoader = "vanilla", blockstate: StateMode = "default",
    uv_detail: UVDetail = "summary",
    dry_run: bool = False, overwrite: Overwrite = "textures", png_encoding: PngEncoding = "default",
) -> ToolOutput[ModelExportReceipt]:
    """Publish a Java model, blockstate and PNGs using the same boxes, UVs and Alpha as review_minecraft_model.

    Projects created by create_minecraft_model embed their geometry, UV mode, version, and front_facing, so you
    can export by filename, block_id, and output_directory alone. Replacing geometry retains unspecified
    project settings. Texture dimensions come from slices or PNGs. When blockstate='facing', rotations
    compensate for front_facing (default 'north').

    Args:
        filename: Active single-frame .aseprite/.ase by default, or a static PNG. Omit for all-png_path bindings.
        block_id: Namespaced ID, e.g. example:windows/blue.
        output_directory: Resource root containing assets.
        preset: Override with a preset (cube/slab/stairs/pane/framed_glass). Omit shape args to reuse an embedded spec or cube.
        elements: Custom boxes, e.g. [{"to":[16,8,16]}]. Defaults to all faces and texture all.
        textures: Bind slices, isolated groups or per-slot png_path files. One slot can sample the whole canvas.
        uv_mode: Project by block position (default auto_relative), fit local size from UV zero, or stretch. Inherits embedded spec when omitted.
        minecraft_version: Java release (default 1.21.1, or embedded spec). Multi-axis rotation needs 1.21.11+, force_translucent 26.1+.
        front_facing: Horizontal side authored as model front ('north', 'south', 'east', 'west'; default 'north', or embedded spec).
        mod_loader: Vanilla by default. Fabric adds client hints. NeoForge adds render_type.
        blockstate: One default variant or four horizontal facing variants calibrated from front_facing.
        uv_detail: 'summary' (default) omits per-face UV entries; pass 'full' to include all face UV records.
        dry_run: Inspect changes and conflicts without writing. Defaults to false.
        overwrite: textures updates PNGs, none protects all changes, all also replaces differing JSON.
        png_encoding: default, auto for smaller lossless output, or indexed for at most 256 entries.
    """
    request = ModelRequest(
        preset=preset, elements=elements, uv_mode=uv_mode,
        minecraft_version=minecraft_version, front_facing=front_facing,
    )
    receipt = await deliver_model(
        filename, request, parse_block_id(block_id), _output_path(output_directory), textures=textures,
        mod_loader=mod_loader, blockstate=blockstate, dry_run=dry_run, overwrite=overwrite, png_encoding=png_encoding,
        uv_detail=uv_detail,
    )
    encoding = f", PNG={png_encoding}" if dry_run or png_encoding == "default" else ""
    summary = (f"{receipt.summary()}. {receipt.settings()}, mod_loader={mod_loader}, blockstate={blockstate}, "
               f"overwrite={overwrite}{encoding}")
    return ToolOutput(summary=summary, data=receipt)


async def export_minecraft_block(
    *, filename: str = "", template: BlockTemplate, block_id: NonEmptyStr, output_directory: NonEmptyStr,
    minecraft_version: str = DEFAULT_MINECRAFT_VERSION, particle_slot: NonEmptyStr | None = None,
    dry_run: bool = False, overwrite: Overwrite = "textures", png_encoding: PngEncoding = "default",
) -> ToolOutput[BlockExportReceipt]:
    """Generate Java block PNGs, bind all six faces in the model and publish a default blockstate.

    Args:
        filename: Single-frame native project. Defaults to active.
        template: Explicit full cube layout matching the named slices and groups.
        block_id: Namespaced block resource ID, including optional resource subdirectories.
        output_directory: Mod resource root containing assets.
        minecraft_version: Verified Java Edition version.
        particle_slot: Existing texture slot for particles. cube defaults to south.
        png_encoding: default, auto for smaller lossless output, or indexed for at most 256 entries.
        dry_run: Compare planned resources without writing.
        overwrite: none protects changes, textures allows PNG updates, all allows JSON changes too.
    """
    version = resolve_minecraft_version(minecraft_version, feature="block")
    resource = parse_block_id(block_id)
    receipt = await deliver_block(
        filename, template, version, resource, _output_path(output_directory),
        particle_slot=particle_slot, dry_run=dry_run, overwrite=overwrite, png_encoding=png_encoding,
    )
    warnings = sum(item.level == "warning" for item in receipt.diagnostics)
    return ToolOutput(summary=f"{receipt.summary()} for {block_id}, {warnings} warning(s)", data=receipt)


async def export_minecraft_plant(
    *,
    filename: str = "",
    model_template: PlantModelName,
    block_id: NonEmptyStr,
    output_directory: NonEmptyStr,
    minecraft_version: str = DEFAULT_MINECRAFT_VERSION,
    frame_index: FrameIndex | None = None,
    tag_name: str = "",
    age_ranges: list[AgeRange] | None = None,
    growth_property: str = "age",
    dry_run: bool = False,
    overwrite: Overwrite = "textures",
    png_encoding: PngEncoding = "default",
) -> ToolOutput[PlantExportReceipt]:
    """Export Minecraft Java Edition static plant PNGs, block model JSONs, and blockstates JSON.

    Read growth stages in timeline order. Use export_minecraft_texture for looping animations.

    Args:
        filename: Native .aseprite/.ase project (defaults to active).
        model_template: Single vanilla plant template for all stages: 'cross' or 'crop'.
        block_id: Full Minecraft block resource ID '<namespace>:<path>', such as 'example:tomato' or 'example:crops/tomato'.
        output_directory: Mod resource root directory containing 'assets/<namespace>/...'.
        minecraft_version: Verified Minecraft Java Edition release version (default '1.21.1').
        frame_index: 1-based source frame to export as a single stage.
        tag_name: Animation tag selecting frames left-to-right; omit both selectors for the full timeline.
        age_ranges: Optional inclusive integer [start, end] growth age ranges, one per selected frame.
        growth_property: Integer blockstate property name when growth stages are present (default 'age').
        png_encoding: default, auto for smaller lossless output, or indexed for at most 256 entries.
        dry_run: Check pixel and JSON differences without writing to the resource root.
        overwrite: none protects changed files, textures allows PNG changes, all also replaces differing JSON.
    """
    version = resolve_minecraft_version(minecraft_version, feature="plant")
    resource = parse_block_id(block_id)
    receipt = await deliver_plant(
        filename, version, resource, _output_path(output_directory),
        model=build_plant_model(model_template), frame_index=frame_index, tag_name=tag_name,
        age_ranges=age_ranges, growth_property=growth_property,
        dry_run=dry_run, overwrite=overwrite, png_encoding=png_encoding,
    )
    warnings = sum(item.level == "warning" for item in receipt.diagnostics)
    return ToolOutput(summary=f"{receipt.summary()} for {block_id}, {warnings} warning(s)", data=receipt)


async def import_image_as_layer(*, filename: str = "", image_path: NonEmptyStr, layer_name: LayerRef,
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
        color = hex_rgba(chroma_key)
        if color[3] != 255:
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
            inputs=[prepared.input_file],
        )
    receipt = ImportReceipt(
        filename=filename, layer_paths=execution.layer_paths, frame=frame_index, **result.model_dump(),
    )
    return ToolOutput(
        summary=f"Import outcome for {image_path}: {result.outcome}",
        data=receipt,
        next=safe_next(_import_layer_next, receipt),
    )
