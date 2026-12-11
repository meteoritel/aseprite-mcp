"""Structural layer/cel checks and explicit animation repairs."""

import re
from typing import Annotated, Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ..core.contracts import ContractModel, FrameIndex, LayerRef, ToolOutput
from ..core.editing import edit_output, execute_edit_operation, execute_edit_with_data
from ..core.operations import run_operation
from ..core.results import AnimationAudit, EditReceipt, SanitizeReport, SceneValidation
from ..core.state import prepare_filename


class LayerFrameRange(ContractModel):
    layer: LayerRef
    ranges: Annotated[list[tuple[FrameIndex, FrameIndex]], Field(min_length=1)]


class OverlapPair(ContractModel):
    a: LayerRef
    b: LayerRef


def _ranges(entries):
    result = []
    for entry in entries or []:
        if isinstance(entry, str):
            name, separator, spans = entry.rpartition(":")
            if not separator or not name.strip():
                raise ToolError(f"Invalid layer_frame_ranges entry {entry!r}; expected layer:1-8,17-24")
            parsed = []
            for span in spans.split(","):
                match = re.fullmatch(r"\s*([1-9][0-9]*)-([1-9][0-9]*)\s*", span)
                if not match or int(match[1]) > int(match[2]):
                    raise ToolError(f"Invalid frame span {span!r} in {entry!r}")
                parsed.append([int(match[1]), int(match[2])])
            entry = {"layer": name.strip(), "ranges": parsed}
        elif isinstance(entry, LayerFrameRange):
            entry = entry.model_dump()
        else:
            entry = LayerFrameRange.model_validate(entry).model_dump()
        if any(start > end for start, end in entry["ranges"]):
            raise ToolError("A layer frame range must end at or after its start")
        result.append(entry)
    return result


def _pairs(entries):
    result = []
    for entry in entries or []:
        if isinstance(entry, str):
            separator = "," if "," in entry else ":"
            names = entry.split(separator)
            if len(names) != 2 or any(not name.strip() for name in names):
                raise ToolError(f"Invalid overlap_pairs entry {entry!r}; expected layerA,layerB")
            entry = {"a": names[0].strip(), "b": names[1].strip()}
        elif isinstance(entry, OverlapPair):
            entry = entry.model_dump()
        else:
            entry = OverlapPair.model_validate(entry).model_dump()
        result.append(entry)
    return result


async def ensure_layers_present(filename: str = "", *, layer_names: Annotated[list[LayerRef], Field(min_length=1)], start_frame: FrameIndex = 1, end_frame: FrameIndex | None = None) -> ToolOutput[EditReceipt]:
    """Create missing cels on existing image layers; every requested layer must resolve.

    Args:
        filename: Project, defaulting to the active file.
        layer_names: Existing leaf image layer names or exact path arrays. No layers are created.
        start_frame: First frame, 1-based.
        end_frame: Last frame, inclusive; omitted means the final frame.
    """
    filename = prepare_filename(filename)
    if not layer_names:
        raise ToolError("Layer names list cannot be empty")
    execution = await execute_edit_operation(
        "ensure_layers_present", {"layer_names": layer_names, "start_frame": start_frame, "end_frame": end_frame}, filename,
    )
    return edit_output("Ensured cels on every requested layer", filename, execution)


async def validate_scene(filename: str = "", *, required_layers: Annotated[list[LayerRef], Field(min_length=1)], start_frame: FrameIndex = 1, end_frame: FrameIndex | None = None) -> ToolOutput[SceneValidation]:
    """Check requested layers and cels, including exact nested paths.

    Args:
        filename: Project, defaulting to the active file.
        required_layers: Explicit layer requirements; this checks structure, not artistic quality.
        start_frame: First frame, 1-based.
        end_frame: Last inclusive frame, or the end of the timeline.
    """
    filename = prepare_filename(filename)
    if not required_layers:
        raise ToolError("Required layers list cannot be empty")
    result = await run_operation(
        "validate_scene", {"required_layers": required_layers, "start_frame": start_frame, "end_frame": end_frame},
        SceneValidation, filename=filename,
    )
    return ToolOutput(summary="Scene layer and cel requirements checked", data=result)


async def audit_animation(filename: str = "", start_frame: FrameIndex = 1, end_frame: FrameIndex | None = None,
                          layer_names: list[LayerRef] | None = None,
                          overlap_pairs: list[str | OverlapPair] | None = None,
                          layer_frame_ranges: list[str | LayerFrameRange] | None = None,
                          report_cels: bool = False, report_bounds: bool = False,
                          max_overlaps: Annotated[int, Field(ge=0)] = 200,
                          max_out_of_range: Annotated[int, Field(ge=0)] = 200) -> ToolOutput[AnimationAudit]:
    """Audit leaf-layer cel bounds and activity across an inclusive frame range.

    Args:
        filename: Project to audit. Defaults to the active project.
        start_frame: First frame to audit.
        end_frame: Last frame to audit, inclusive. Defaults to the last project frame.
        layer_names: Exact targets; omitted selects all nested leaf layers.
        overlap_pairs: Objects with a/b layer references, or legacy layerA,layerB strings.
        layer_frame_ranges: Objects with layer/ranges, or legacy layer:1-8,17-24 strings.
        report_cels: Include cel entries per frame.
        report_bounds: Include cel bounds; overlaps compare bounding rectangles.
        max_overlaps: Maximum overlap samples.
        max_out_of_range: Maximum out-of-range samples.
    """
    filename = prepare_filename(filename)
    opts = dict(start_frame=start_frame, end_frame=end_frame, layer_names=layer_names,
                ranges=_ranges(layer_frame_ranges), pairs=_pairs(overlap_pairs), report_bounds=report_bounds)
    opts.update(report_cels=report_cels, max_overlaps=max_overlaps, max_out_of_range=max_out_of_range)
    result = await run_operation("audit_animation", opts, AnimationAudit, filename=filename)
    return ToolOutput(summary="Animation structure audited", data=result.model_dump(exclude_unset=True))


async def animation_sanitize(filename: str = "", start_frame: FrameIndex = 1, end_frame: FrameIndex | None = None,
                             layer_names: list[LayerRef] | None = None, layer_order: list[LayerRef] | None = None,
                             layer_frame_ranges: list[str | LayerFrameRange] | None = None,
                             ensure_layers: list[LayerRef] | None = None, overlap_pairs: list[str | OverlapPair] | None = None,
                             report_bounds: bool = False, max_overlaps: Annotated[int, Field(ge=0)] = 200,
                             ignore_full_canvas_overlaps: bool = True,
                             out_of_range_action: Literal["set_opacity_zero", "delete_cels", "none"] = "set_opacity_zero",
                             out_of_range_opacity: Annotated[int, Field(ge=0, le=255)] = 0,
                             report_only: bool = False, include_stats: bool = True) -> ToolOutput[SanitizeReport]:
    """Repair cel activity and optionally reorder sibling layers, or report proposed effects.

    Args:
        filename: Project to inspect or edit. Defaults to the active project.
        start_frame: First frame to inspect.
        end_frame: Last frame to inspect, inclusive. Defaults to the last project frame.
        layer_names: Targets; omitted selects every nested leaf layer.
        layer_order: Existing sibling leaf layers in bottom-to-top order; mixed parents fail.
        layer_frame_ranges: Structured layer/ranges objects or legacy layer:1-8 strings.
        ensure_layers: Existing image layers whose missing cels should be created.
        overlap_pairs: Structured a/b references or legacy layerA,layerB strings.
        report_bounds: Include both cel bounding rectangles in overlap samples.
        max_overlaps: Maximum number of overlap samples in the report.
        ignore_full_canvas_overlaps: Skip comparisons involving full-canvas cels.
        out_of_range_action: Action for cels outside their allowed activity ranges.
        out_of_range_opacity: Replacement opacity (0-255) for the set_opacity_zero action.
        report_only: Report effects without saving or changing the project.
        include_stats: Include per-layer cel and frame counts in layer_stats.
    """
    filename = prepare_filename(filename)
    opts = dict(start_frame=start_frame, end_frame=end_frame, layer_names=layer_names,
                ranges=_ranges(layer_frame_ranges), pairs=_pairs(overlap_pairs), report_bounds=report_bounds,
                layer_order=layer_order, ensure_layers=ensure_layers)
    opts.update(
        report_only=report_only, include_stats=include_stats, max_overlaps=max_overlaps,
        ignore_full_canvas_overlaps=ignore_full_canvas_overlaps,
        out_of_range_action=out_of_range_action, out_of_range_opacity=out_of_range_opacity,
    )
    _, result = await execute_edit_with_data("animation_sanitize", opts, SanitizeReport, filename=filename)
    return ToolOutput(summary="Animation repair report" if report_only else "Animation consistency processed", data=result.model_dump(exclude_unset=True))
