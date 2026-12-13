from typing import Annotated

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ..core.contracts import OFFSET_LAYER_SELECTION, Byte, ContractModel, FrameIndex, LayerRef, PositiveInt, ToolOutput
from ..core.editing import edit_output, execute_edit_operation, execute_edit_with_data
from ..core.inspection import read_sprite_info
from ..core.results import EditReceipt, SpriteInfo
from ..core.state import prepare_filename
from ..core.workflow import build_next_steps

async def add_frames(filename: str = "", *, count: PositiveInt, duration_ms: PositiveInt | None = None) -> ToolOutput[EditReceipt]:
    """Add one or more frames to a sprite and optionally set their duration.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        count: Number of frames to add
        duration_ms: Optional duration for each new frame in milliseconds
    """
    filename = prepare_filename(filename)

    if count < 1:
        raise ToolError("Count must be >= 1")

    execution, first_added = await execute_edit_with_data(
        "add_frames", {"count": count, "duration_ms": duration_ms}, int, filename=filename,
    )
    return edit_output(f"Added {count} frames to {filename}", filename, execution, frame=first_added)

async def set_frame_duration_all(filename: str = "", *, duration_ms: PositiveInt) -> ToolOutput[EditReceipt]:
    """Set the duration of all frames in milliseconds.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        duration_ms: Duration in milliseconds
    """
    filename = prepare_filename(filename)
    if duration_ms <= 0:
        raise ToolError("Duration must be > 0")

    execution = await execute_edit_operation(
        "set_frame_duration_all", {"duration_ms": duration_ms,}, filename,
    )
    return edit_output(f"Set duration of all frames to {duration_ms}ms in {filename}", filename, execution, None)


class FrameDurationEdit(ContractModel):
    frame_index: FrameIndex
    duration_ms: PositiveInt


async def set_frame_durations(
    filename: str = "", *, frames: Annotated[list[FrameDurationEdit], Field(min_length=1)],
) -> ToolOutput[EditReceipt]:
    """Set individual durations for one or more frames in one native edit.

    Args:
        filename: Aseprite file to modify, defaulting to the active project.
        frames: Distinct 1-based frame indices and positive durations in milliseconds.
    """
    filename = prepare_filename(filename)
    execution = await execute_edit_operation(
        "set_frame_durations", {"frames": [frame.model_dump() for frame in frames]}, filename,
    )
    return edit_output(f"Set frame durations in {filename}", filename, execution, frame=frames[0].frame_index)


async def set_layer_visibility(filename: str = "", *, layer_name: LayerRef, visible: bool = True) -> ToolOutput[EditReceipt]:
    """Set layer visibility by name.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        layer_name: Layer name to target
        visible: Whether the layer should be visible
    """
    filename = prepare_filename(filename)

    execution = await execute_edit_operation(
        "set_layer_visibility", {"layer_name": layer_name, "visible": visible,}, filename,
    )
    return edit_output(f"Layer '{layer_name}' visibility set to {visible} in {filename}", filename, execution, None)

async def set_layer_opacity(filename: str = "", *, layer_name: LayerRef, opacity: Byte) -> ToolOutput[EditReceipt]:
    """Set layer opacity by name (0-255).

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        layer_name: Layer name to target
        opacity: Opacity value 0-255
    """
    filename = prepare_filename(filename)
    if opacity < 0 or opacity > 255:
        raise ToolError("Opacity must be between 0 and 255")

    execution = await execute_edit_operation(
        "set_layer_opacity", {"layer_name": layer_name, "opacity": opacity,}, filename,
    )
    return edit_output(f"Layer '{layer_name}' opacity set to {opacity} in {filename}", filename, execution, None)

async def get_sprite_info(filename: str = "") -> ToolOutput[SpriteInfo]:
    """Read canvas, layer tree, frame durations and tag metadata.

    Args:
        filename: Native project to inspect. Defaults to the active project.
    """
    filename = prepare_filename(filename)
    info = await read_sprite_info(filename)
    return ToolOutput(summary='Get sprite info completed', data=info, next=build_next_steps("get_sprite_info", arguments={"filename": filename}, data=info))


async def duplicate_frame_range(filename: str = "", *, start_frame: FrameIndex, end_frame: FrameIndex, times: PositiveInt = 1) -> ToolOutput[EditReceipt]:
    """Duplicate a frame range and append copies to the end.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        start_frame: Starting frame index (1-based)
        end_frame: Ending frame index (1-based, inclusive)
        times: Number of times to append the range (default: 1)
    """
    filename = prepare_filename(filename)
    if times < 1:
        raise ToolError("Times must be >= 1")

    execution, first_added = await execute_edit_with_data(
        "duplicate_frame_range", {"start_frame": start_frame, "end_frame": end_frame, "times": times}, int, filename=filename,
    )
    return edit_output(f"Duplicated frames {start_frame}-{end_frame} (x{times}) in {filename}", filename, execution, frame=first_added)

async def set_cel_position(filename: str='', *, layer_name: LayerRef, frame_index: FrameIndex, x: int, y: int, create_if_missing: bool=False, source_frame_index: FrameIndex | None=None) -> ToolOutput[EditReceipt]:
    """Set a cel's position in a specific layer and frame.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        layer_name: Layer name to target
        frame_index: Frame index starting at 1
        x: X position in pixels
        y: Y position in pixels
        create_if_missing: Create the cel if it does not exist
        source_frame_index: Optional frame to copy the cel image from
    """
    filename = prepare_filename(filename)


    execution = await execute_edit_operation(
        "set_cel_position", {"source_frame_index": source_frame_index, "layer_name": layer_name, "frame_index": frame_index,
         "create_if_missing": create_if_missing, "x": x, "y": y,}, filename,
    )
    return edit_output(f"Cel position set to ({x}, {y}) on '{layer_name}' frame {frame_index} in {filename}", filename, execution, frame_index)

async def tween_cel_positions(filename: str = "", *, layer_name: LayerRef, start_frame: FrameIndex, end_frame: FrameIndex, start_x: int, start_y: int, end_x: int, end_y: int, create_missing_cels: bool = False, source_frame_index: FrameIndex | None = None) -> ToolOutput[EditReceipt]:
    """Tween cel positions linearly across a frame range.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        layer_name: Layer name to target
        start_frame: Starting frame index (1-based)
        end_frame: Ending frame index (1-based, inclusive)
        start_x: Starting X position in pixels
        start_y: Starting Y position in pixels
        end_x: Ending X position in pixels
        end_y: Ending Y position in pixels
        create_missing_cels: Create missing cels during tween
        source_frame_index: Optional frame to copy the cel image from
    """
    filename = prepare_filename(filename)


    execution = await execute_edit_operation(
        "tween_cel_positions", {"source_frame_index": source_frame_index, "layer_name": layer_name, "start_frame": start_frame,
         "end_frame": end_frame, "start_x": start_x, "end_x": end_x, "start_y": start_y, "end_y": end_y,
         "create_missing_cels": create_missing_cels,}, filename,
    )
    return edit_output(f"Tweened cel positions on '{layer_name}' frames {start_frame}-{end_frame} in {filename}", filename, execution, frame=start_frame)

async def offset_cel_positions(
    filename: str = "", *, layer_name: LayerRef | None = None,
    layer_names: Annotated[list[LayerRef], Field(min_length=1)] | None = None,
    start_frame: FrameIndex, end_frame: FrameIndex, dx: int, dy: int,
) -> ToolOutput[EditReceipt]:
    """Offset cel positions by a delta across a frame range.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        layer_name: Single layer name or exact path. Mutually exclusive with layer_names.
        layer_names: Multiple layer names or exact paths. Missing cels are skipped.
        start_frame: Starting frame index (1-based)
        end_frame: Ending frame index (1-based, inclusive)
        dx: X delta in pixels
        dy: Y delta in pixels
    """
    selection = OFFSET_LAYER_SELECTION.select({"layer_name": layer_name, "layer_names": layer_names})
    selected_layers = [layer_name] if selection == "layer_name" else layer_names
    filename = prepare_filename(filename)

    execution = await execute_edit_operation(
        "offset_cel_positions",
        {"layer_names": selected_layers, "start_frame": start_frame, "end_frame": end_frame, "dx": dx, "dy": dy},
        filename,
    )
    return edit_output(f"Offset cel positions by ({dx}, {dy}) in frames {start_frame}-{end_frame} of {filename}",
                       filename, execution, frame=start_frame)

async def create_cel(filename: str='', *, layer_name: LayerRef, frame_index: FrameIndex, x: int=0, y: int=0) -> ToolOutput[EditReceipt]:
    """Create an empty cel on a layer/frame.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        layer_name: Layer name to target
        frame_index: Frame index starting at 1
        x: X position in pixels
        y: Y position in pixels
    """
    filename = prepare_filename(filename)

    execution = await execute_edit_operation(
        "create_cel", {"frame_index": frame_index, "layer_name": layer_name, "x": x, "y": y,}, filename,
    )
    return edit_output(f"Cel created on '{layer_name}' frame {frame_index} in {filename}", filename, execution, frame_index)

async def clear_cel(filename: str='', *, layer_name: LayerRef, frame_index: FrameIndex) -> ToolOutput[EditReceipt]:
    """Delete a cel on a layer/frame.

    Args:
        filename: Project to edit. Defaults to the active project.
        layer_name: Image layer containing the cel.
        frame_index: Frame containing the cel, starting at 1.
    """
    filename = prepare_filename(filename)

    execution = await execute_edit_operation(
        "clear_cel", {"frame_index": frame_index, "layer_name": layer_name,}, filename,
    )
    return edit_output(f"Cel cleared on '{layer_name}' frame {frame_index} in {filename}", filename, execution, frame_index)

async def copy_cel(filename: str = "", *, layer_name: LayerRef, source_frame: FrameIndex, target_frame: FrameIndex, replace: bool = True, create_target_frame: bool = True) -> ToolOutput[EditReceipt]:
    """Copy a cel snapshot, optionally extending the timeline for its target.

    Args:
        filename: Source project (defaults to the active file)
        layer_name: Explicit layer name or group path
        source_frame: Source frame, 1-based; must contain a cel
        target_frame: Target frame, 1-based
        replace: Replace an existing target cel (default True)
        create_target_frame: Extend the timeline when required (default True)
    """
    filename = prepare_filename(filename)
    execution, added = await execute_edit_with_data(
        "copy_cel", {"source_frame": source_frame, "target_frame": target_frame,
         "create_target_frame": create_target_frame, "layer_name": layer_name, "replace": replace,}, int, filename=filename,
    )
    note = f" ({added} frame(s) auto-created)" if added else ""
    return edit_output(f"Cel copied on '{layer_name}' from frame {source_frame} to frame {target_frame}{note} in {filename}", filename, execution, target_frame)

async def copy_frame(filename: str = "", *, source_frame: FrameIndex, target_frame: FrameIndex | None = None, overwrite: bool = True) -> ToolOutput[EditReceipt]:
    """Copy all grouped and hidden cels; append when target_frame is omitted.

    Existing target durations and tags are preserved. An appended frame uses
    the source duration.

    Args:
        filename: Project to edit. Defaults to the active project.
        source_frame: Existing frame to copy.
        target_frame: Existing destination frame. Omit to append a frame.
        overwrite: Replace occupied target cels when true. False fills only missing cels in an existing frame.
    """
    filename = prepare_filename(filename)
    execution, destination_frame = await execute_edit_with_data(
        "copy_frame", {"source_frame": source_frame, "target_frame": target_frame, "overwrite": overwrite,}, int, filename=filename,
    )
    return edit_output(f"Frame {source_frame} copied to {destination_frame} in {filename}", filename, execution, destination_frame)

async def propagate_frame_to_range(filename: str = "", *, source_frame: FrameIndex, start_frame: FrameIndex, end_frame: FrameIndex, overwrite: bool = True) -> ToolOutput[EditReceipt]:
    """Copy source cels throughout an inclusive frame range, preserving durations.

    Args:
        filename: Project to edit. Defaults to the active project.
        source_frame: Existing frame to copy. It is skipped if included in the range.
        start_frame: First destination frame.
        end_frame: Last destination frame, inclusive.
        overwrite: Replace occupied destination cels when true. False fills only missing cels.
    """
    filename = prepare_filename(filename)
    execution = await execute_edit_operation(
        "propagate_frame_to_range", {"source_frame": source_frame, "start_frame": start_frame, "end_frame": end_frame,
         "overwrite": overwrite,}, filename,
    )
    return edit_output(f"Propagated frame {source_frame} to frames {start_frame}-{end_frame} in {filename}", filename, execution, frame=start_frame)

async def set_tag(filename: str = "", *, name: str, from_frame: FrameIndex, to_frame: FrameIndex, direction: str = "forward") -> ToolOutput[EditReceipt]:
    """Create or update an animation tag on the sprite.

    Args:
        filename: Native project to edit. Defaults to the active project.
        name: Tag name. A matching tag is updated.
        from_frame: First frame of the tag.
        to_frame: Last frame of the tag, inclusive.
        direction: forward, reverse, pingpong or pingpong_reverse.
    """
    filename = prepare_filename(filename)

    ani_dirs = {
        "forward": "FORWARD",
        "reverse": "REVERSE",
        "pingpong": "PING_PONG",
        "pingpong_reverse": "PING_PONG_REVERSE",
    }
    if direction not in ani_dirs:
        raise ToolError(f"Unsupported direction '{direction}' (forward, reverse, pingpong, pingpong_reverse)")

    execution = await execute_edit_operation(
        "set_tag", {"from_frame": from_frame, "to_frame": to_frame, "name": name, "direction": ani_dirs[direction],}, filename,
    )
    next_steps = build_next_steps("set_tag", arguments={
        "filename": filename, "from_frame": from_frame, "to_frame": to_frame,
    })
    return edit_output(f"Tag '{name}' set to frames {from_frame}-{to_frame} (direction={direction}) in {filename}",
                       filename, execution, next_steps=next_steps)

async def propagate_cels(filename: str = "", *, layer_names: list[LayerRef], source_frame: FrameIndex, start_frame: FrameIndex, end_frame: FrameIndex, replace: bool = True) -> ToolOutput[EditReceipt]:
    """Copy cels from a source frame to a range of frames for specific layers.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        layer_names: List of layer names to copy
        source_frame: Frame index to copy from (1-based)
        start_frame: Start frame index (1-based)
        end_frame: End frame index (1-based, inclusive)
        replace: Whether to overwrite existing cels (default: True)
    """
    filename = prepare_filename(filename)
    if not layer_names:
        raise ToolError("Layer names list cannot be empty")

    execution = await execute_edit_operation(
        "propagate_cels", {"source_frame": source_frame, "start_frame": start_frame, "end_frame": end_frame,
         "layer_names": layer_names, "replace": replace,}, filename,
    )
    return (
        edit_output(f"Propagated cels from frame {source_frame} to frames {start_frame}-{end_frame} "
        f"for layers {layer_names} in {filename}", filename, execution, frame=start_frame)
    )

async def tween_cel_positions_eased(filename: str = "", *, layer_name: LayerRef, start_frame: FrameIndex, end_frame: FrameIndex, start_x: int, start_y: int, end_x: int, end_y: int, easing: str = "smoothstep", create_missing_cels: bool = False, source_frame_index: FrameIndex | None = None) -> ToolOutput[EditReceipt]:
    """Tween cel positions with easing across a frame range.

    Args:
        filename: Project to edit. Defaults to the active project.
        layer_name: Image layer whose cels move.
        start_frame: First frame of the tween.
        end_frame: Last frame of the tween, inclusive.
        start_x: Starting horizontal position in sprite pixels.
        start_y: Starting vertical position in sprite pixels.
        end_x: Ending horizontal position in sprite pixels.
        end_y: Ending vertical position in sprite pixels.
        easing: linear, ease_in, ease_out, ease_in_out or smoothstep.
        create_missing_cels: Copy a source cel into missing frames when true.
        source_frame_index: Frame to copy from when filling missing cels. Defaults to start_frame.
    """
    filename = prepare_filename(filename)

    easing = (easing or "smoothstep").lower().strip()
    if easing not in {"linear", "ease_in", "ease_out", "ease_in_out", "smoothstep"}:
        raise ToolError("Unsupported easing (linear, ease_in, ease_out, ease_in_out, smoothstep)")


    execution = await execute_edit_operation(
        "tween_cel_positions_eased", {"layer_name": layer_name, "start_frame": start_frame, "end_frame": end_frame, "easing": easing,
         "start_x": start_x, "end_x": end_x, "start_y": start_y, "end_y": end_y,
         "create_missing_cels": create_missing_cels, "source_frame_index": source_frame_index,}, filename,
    )
    return (
        edit_output(f"Tweened cel positions ({easing}) on '{layer_name}' frames {start_frame}-{end_frame} "
        f"in {filename}", filename, execution, frame=start_frame)
    )

async def oscillate_cel_positions(filename: str = "", *, layer_name: LayerRef, start_frame: FrameIndex, end_frame: FrameIndex, amplitude_x: int = 0, amplitude_y: int = 0, cycles: float = 1.0, phase_deg: float = 0.0, create_missing_cels: bool = False, source_frame_index: FrameIndex | None = None) -> ToolOutput[EditReceipt]:
    """Offset each cel from its current position using sine and cosine.

    Args:
        filename: Project to edit. Defaults to the active project.
        layer_name: Image layer whose cels move.
        start_frame: First frame of the oscillation.
        end_frame: Last frame of the oscillation, inclusive.
        amplitude_x: Horizontal sine amplitude in pixels.
        amplitude_y: Vertical cosine amplitude in pixels.
        cycles: Number of wave periods across the range. Fractions are allowed.
        phase_deg: Initial wave phase in degrees.
        create_missing_cels: Copy a source cel into missing frames when true.
        source_frame_index: Frame to copy from when filling missing cels. Defaults to start_frame.
    """
    filename = prepare_filename(filename)


    execution = await execute_edit_operation(
        "oscillate_cel_positions", {"layer_name": layer_name, "start_frame": start_frame, "end_frame": end_frame,
         "amplitude_x": amplitude_x, "amplitude_y": amplitude_y, "cycles": cycles,
         "phase_deg": phase_deg, "create_missing_cels": create_missing_cels,
         "source_frame_index": source_frame_index,}, filename,
    )
    return (
        edit_output(f"Oscillated cel positions on '{layer_name}' frames {start_frame}-{end_frame} "
        f"in {filename}", filename, execution, frame=start_frame)
    )

async def tween_cel_opacity_eased(filename: str = "", *, layer_name: LayerRef, start_frame: FrameIndex, end_frame: FrameIndex, start_opacity: Byte, end_opacity: Byte, easing: str = "smoothstep", create_missing_cels: bool = False, source_frame_index: FrameIndex | None = None) -> ToolOutput[EditReceipt]:
    """Tween cel opacity with easing across a frame range.

    Args:
        filename: Project to edit. Defaults to the active project.
        layer_name: Image layer whose cel opacity changes.
        start_frame: First frame of the tween.
        end_frame: Last frame of the tween, inclusive.
        start_opacity: Starting opacity, from 0 (transparent) to 255 (opaque).
        end_opacity: Ending opacity, from 0 (transparent) to 255 (opaque).
        easing: linear, ease_in, ease_out, ease_in_out or smoothstep.
        create_missing_cels: Copy a source cel into missing frames when true.
        source_frame_index: Frame to copy from when filling missing cels. Defaults to start_frame.
    """
    filename = prepare_filename(filename)
    if start_opacity < 0 or start_opacity > 255 or end_opacity < 0 or end_opacity > 255:
        raise ToolError("Opacity must be between 0 and 255")

    easing = (easing or "smoothstep").lower().strip()
    if easing not in {"linear", "ease_in", "ease_out", "ease_in_out", "smoothstep"}:
        raise ToolError("Unsupported easing (linear, ease_in, ease_out, ease_in_out, smoothstep)")


    execution = await execute_edit_operation(
        "tween_cel_opacity_eased", {"layer_name": layer_name, "start_frame": start_frame, "end_frame": end_frame, "easing": easing,
         "start_opacity": start_opacity, "end_opacity": end_opacity,
         "create_missing_cels": create_missing_cels, "source_frame_index": source_frame_index,}, filename,
    )
    return (
        edit_output(f"Tweened cel opacity ({easing}) on '{layer_name}' frames {start_frame}-{end_frame} "
        f"in {filename}", filename, execution, frame=start_frame)
    )

async def tween_cel_scale_eased(filename: str = "", *, layer_name: LayerRef, start_frame: FrameIndex, end_frame: FrameIndex, start_scale: float, end_scale: float, easing: str = "smoothstep", anchor: str = "center", replace: bool = True, create_missing_cels: bool = True, source_frame_index: FrameIndex | None = None) -> ToolOutput[EditReceipt]:
    """Build a cel scale tween from a single source image.

    Args:
        filename: Project to edit. Defaults to the active project.
        layer_name: Image layer containing the source and destination cels.
        start_frame: First frame of the tween.
        end_frame: Last frame of the tween, inclusive.
        start_scale: Positive starting multiplier of the source dimensions.
        end_scale: Positive ending multiplier of the source dimensions.
        easing: linear, ease_in, ease_out, ease_in_out or smoothstep.
        anchor: Fixed point of the scaled image, center or topleft.
        replace: Remove existing destination cels so scaled copies can take their place.
        create_missing_cels: Create scaled cels in empty destinations, including slots cleared by replace.
        source_frame_index: Frame containing the original cel to resize. Defaults to start_frame.
    """
    filename = prepare_filename(filename)
    if start_scale <= 0 or end_scale <= 0:
        raise ToolError("Scale must be > 0")

    easing = (easing or "smoothstep").lower().strip()
    if easing not in {"linear", "ease_in", "ease_out", "ease_in_out", "smoothstep"}:
        raise ToolError("Unsupported easing (linear, ease_in, ease_out, ease_in_out, smoothstep)")

    anchor = (anchor or "center").lower().strip()
    if anchor not in {"center", "topleft"}:
        raise ToolError("Unsupported anchor (center, topleft)")


    execution = await execute_edit_operation(
        "tween_cel_scale_eased", {"layer_name": layer_name, "start_frame": start_frame, "end_frame": end_frame,
         "source_frame_index": source_frame_index, "easing": easing, "start_scale": start_scale,
         "end_scale": end_scale, "replace": replace, "create_missing_cels": create_missing_cels,
         "anchor": anchor,}, filename,
    )
    return (
        edit_output(f"Tweened cel scale ({easing}) on '{layer_name}' frames {start_frame}-{end_frame} "
        f"in {filename}", filename, execution, frame=start_frame)
    )


async def delete_frame(filename: str = "", *, frame_index: FrameIndex) -> ToolOutput[EditReceipt]:
    """Delete a frame by index.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        frame_index: Frame index starting at 1
    """
    filename = prepare_filename(filename)

    execution = await execute_edit_operation(
        "delete_frame", {"frame_index": frame_index,}, filename,
    )
    return edit_output(
        f"Frame {frame_index} deleted from {filename}", filename, execution, frame_index, tool_name="delete_frame",
    )


async def delete_tag(filename: str = "", *, name: str) -> ToolOutput[EditReceipt]:
    """Delete an animation tag by name.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        name: Tag name to delete
    """
    filename = prepare_filename(filename)

    execution = await execute_edit_operation(
        "delete_tag", {"name": name,}, filename,
    )
    return edit_output(f"Tag '{name}' deleted from {filename}", filename, execution, None)


async def set_cel_opacity(filename: str='', *, layer_name: LayerRef, frame_index: FrameIndex, opacity: Byte) -> ToolOutput[EditReceipt]:
    """Set the opacity of a single cel (0-255).

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        layer_name: Layer containing the cel
        frame_index: Frame index starting at 1
        opacity: Opacity 0 (transparent) to 255 (opaque)
    """
    filename = prepare_filename(filename)
    if not (0 <= opacity <= 255):
        raise ToolError("Opacity must be between 0 and 255")

    execution = await execute_edit_operation(
        "set_cel_opacity", {"frame_index": frame_index, "layer_name": layer_name, "opacity": opacity,}, filename,
    )
    return edit_output(f"Cel opacity set to {opacity} on '{layer_name}' frame {frame_index} in {filename}", filename, execution, frame_index)
