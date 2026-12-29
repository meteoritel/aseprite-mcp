"""Native Aseprite filters with explicit layer/frame targeting."""

from typing import Annotated, Literal, get_args

from pydantic import Field

from ..core.colors import hex_rgb
from ..core.contracts import ContractModel, FrameIndex, HexColor, LayerRef, NextStep, Region, ToolOutput
from ..core.editing import edit_output, execute_edit_operation, execute_edit_with_data
from ..core.image_read import is_raster_image, raster_extract_palette
from ..core.results import EditReceipt, ExtractedPalette
from ..core.state import prepare_filename
from ..core.workflow import inspect_project_steps, next_step, reference_steps, safe_next


def _convolution_matrices_next() -> list[NextStep]:
    return [next_step("get_sprite_info", when="select a native project to filter", args={}, missing=("filename",))]

# Built-in convolution-matrix resource names (Aseprite data/convmatr.def).
ConvolutionMatrix = Literal[
    "brightness", "contrast", "negative",
    "blur-3x3", "blur-3x3-hard", "blur-5x5", "blur-7x7", "blur-9x9", "blur-17x17",
    "blur-5x3-left", "blur-17x3-left", "blur-3x17-top",
    "blur-5x5-diagonal(\\)", "blur-5x5-diagonal(/)",
    "sharpen-3x3", "sharpen-5x5", "sharpen-7x7",
    "edges-find", "edges-find-horizontal", "edges-find-vertical",
    "misc-contour", "misc-texturize", "misc-emboss", "misc-marmolize",
    "misc-rock", "misc-rock-edges",
    "drunk-3x3_x", "drunk-3x3_+", "drunk-5x5_x", "drunk-5x5_+",
    "drunk-7x7_x", "drunk-7x7_+", "drunk-9x9_x", "drunk-9x9_+",
    "drunk-17x17_x", "drunk-17x17_+", "drunk-17x17_o",
    "outline-transparent-layer-(cross)", "outline-transparent-layer-(square)",
]
PercentAdjustment = Annotated[int, Field(ge=-100, le=100)]


async def outline_native(
    filename: str = "", *, layer_name: LayerRef, frame_index: FrameIndex, color: HexColor = "#000000",
    place: Literal["outside", "inside"] = "outside", matrix: Literal["circle", "square"] = "circle",
) -> ToolOutput[EditReceipt]:
    """Apply Aseprite's outline filter with inside/outside placement and a brush shape.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        layer_name: Explicit image layer name or exact path from get_sprite_info.
        frame_index: 1-based frame
        color: outline colour as #RRGGBB
        place: "outside" or "inside"
        matrix: "circle" or "square"
    """
    filename = prepare_filename(filename)
    rgb = hex_rgb(color)
    execution = await execute_edit_operation(
        "outline_native",
        {"layer_name": layer_name, "frame_index": frame_index,
         "rgba": (*rgb, 255), "place": place, "matrix": matrix},
        filename,
    )
    return edit_output(f"Outlined ({place}, {matrix}) {layer_name} in {filename}", filename, execution, frame_index)


async def adjust_hsl_native(
    filename: str = "", *, layer_name: LayerRef, frame_index: FrameIndex,
    hue: Annotated[int, Field(ge=-180, le=180)] = 0,
    saturation: PercentAdjustment = 0, lightness: PercentAdjustment = 0,
    region: Region | None = None,
) -> ToolOutput[EditReceipt]:
    """Apply Aseprite's native HSL filter to a cel or rectangular selection.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        layer_name: Explicit image layer name or exact path from get_sprite_info.
        frame_index: 1-based frame
        hue: -180..180 (degrees)
        saturation: -100..100
        lightness: -100..100
        region: Canvas rectangle. Omit to filter the whole cel.
    """
    filename = prepare_filename(filename)
    execution = await execute_edit_operation(
        "adjust_hsl_native",
        {"layer_name": layer_name, "frame_index": frame_index,
         "hue": hue, "saturation": saturation, "lightness": lightness,
         "region": region.model_dump() if region is not None else None},
        filename,
    )
    return edit_output(f"Adjusted HSL on {layer_name} in {filename}", filename, execution, frame_index)


async def adjust_brightness_contrast(
    filename: str = "", *, layer_name: LayerRef, frame_index: FrameIndex,
    brightness: PercentAdjustment = 0, contrast: PercentAdjustment = 0,
    region: Region | None = None,
) -> ToolOutput[EditReceipt]:
    """Native Brightness/Contrast filter (app.command.BrightnessContrast).

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        layer_name: Explicit image layer name or exact path from get_sprite_info.
        frame_index: 1-based frame
        brightness: -100..100
        contrast: -100..100
        region: Canvas rectangle. Omit to filter the whole cel.
    """
    filename = prepare_filename(filename)
    execution = await execute_edit_operation(
        "adjust_brightness_contrast",
        {"layer_name": layer_name, "frame_index": frame_index,
         "brightness": brightness, "contrast": contrast, "region": region.model_dump() if region is not None else None},
        filename,
    )
    return edit_output(f"Adjusted brightness/contrast on {layer_name} in {filename}", filename, execution, frame_index)


async def invert_colors(filename: str='', *, layer_name: LayerRef, frame_index: FrameIndex, region: Region | None = None) -> ToolOutput[EditReceipt]:
    """Native colour inversion (app.command.InvertColor).

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        layer_name: Explicit image layer name or exact path from get_sprite_info.
        frame_index: 1-based frame
        region: Canvas rectangle. Omit to filter the whole cel.
    """
    filename = prepare_filename(filename)
    execution = await execute_edit_operation(
        "invert_colors",
        {"layer_name": layer_name, "frame_index": frame_index,
         "region": region.model_dump() if region is not None else None},
        filename,
    )
    return edit_output(f"Inverted colours on {layer_name} in {filename}", filename, execution, frame_index)


async def apply_convolution(
    filename: str = "", *, matrix: ConvolutionMatrix, layer_name: LayerRef, frame_index: FrameIndex,
    region: Region | None = None,
) -> ToolOutput[EditReceipt]:
    """Native convolution filter (blur / sharpen / edge / emboss …).

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        matrix: a built-in matrix name (see list_convolution_matrices),
            e.g. "blur-3x3", "sharpen-3x3", "edges-find", "misc-emboss"
        layer_name: Explicit image layer name or exact path from get_sprite_info.
        frame_index: 1-based frame
        region: Canvas rectangle. Omit to filter the whole cel.
    """
    filename = prepare_filename(filename)
    execution = await execute_edit_operation(
        "apply_convolution",
        {"layer_name": layer_name, "frame_index": frame_index,
         "matrix": matrix, "region": region.model_dump() if region is not None else None},
        filename,
    )
    return edit_output(f"Applied convolution '{matrix}' on {layer_name} in {filename}", filename, execution, frame_index)


async def list_convolution_matrices() -> ToolOutput[list[str]]:
    """List the built-in convolution-matrix names usable with apply_convolution.

    Returns:
        JSON array of matrix resource names.
    """
    return ToolOutput(
        summary='List convolution matrices completed',
        data=sorted(get_args(ConvolutionMatrix)),
        next=safe_next(_convolution_matrices_next),
    )


class _QuantizedPalette(ContractModel):
    colors: list[str]
    count: int
    transparent_index: int | None = None
    palette_size: int


async def extract_palette(
    filename: str = "",
    max_colors: Annotated[int, Field(ge=1, le=256)] = 16,
    with_alpha: bool = False,
) -> ToolOutput[ExtractedPalette]:
    """Quantize and save a native project's palette, or sample an external image read-only.

    For native `.aseprite`/`.ase` projects, runs Aseprite ColorQuantization and
    writes the resulting palette back to the sprite (requires RGB mode). For
    external `.png`/`.bmp`/`.webp` reference images, extracts the optimal
    palette in read-only mode without modifying the file or active project.

    `max_colors` is a slot budget, not a promise of that many colours:
    slot 0 is reserved for transparency when present, so expect at most
    `max_colors - 1` usable colours.

    Args:
        filename: Native project (defaults to active file) or external raster image (.png/.bmp/.webp, read-only)
        max_colors: palette slot cap, 1..256 (fewer if the art has fewer)
        with_alpha: include alpha when quantizing

    Returns:
        JSON {colors: [#RRGGBB, ...], count, transparent_index, max_colors,
        palette_size}.
    """
    external_raster = bool(filename) and is_raster_image(filename)
    filename = prepare_filename(filename, anchor=not external_raster)
    if is_raster_image(filename):
        return ToolOutput(
            summary="Read-only palette extracted from external image (file untouched)",
            data=raster_extract_palette(filename, max_colors=max_colors, with_alpha=with_alpha),
            next=safe_next(reference_steps, filename),
        )
    _, palette = await execute_edit_with_data(
        "extract_palette", {"max_colors": max_colors, "with_alpha": with_alpha}, _QuantizedPalette, filename=filename,
    )
    return ToolOutput(
        summary="Extract palette completed",
        data={**palette.model_dump(), "max_colors": max_colors},
        next=safe_next(inspect_project_steps, filename),
    )
