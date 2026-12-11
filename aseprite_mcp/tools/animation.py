from mcp.server.mcpserver.exceptions import ToolError

from ..core.contracts import Byte, FrameIndex, LayerRef, PositiveInt, ToolOutput
from ..core.editing import edit_output, execute_edit_operation, execute_edit_with_data
from ..core.inspection import read_sprite_info
from ..core.results import EditReceipt, SpriteInfo
from ..core.state import prepare_filename
from ..core.workflow import build_next_steps

async def add_frames(filename: str = "", *, count: PositiveInt, duration_ms: PositiveInt | None = None) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Add multiple frames to a sprite and optionally set their duration.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        count: Number of frames to add
        duration_ms: Optional duration for each new frame in milliseconds
    """
    filename = prepare_filename(filename)

    if count < 1:
        raise ToolError("Count must be >= 1")

    execution = await execute_edit_operation(
        "add_frames", {"count": count, "duration_ms": duration_ms,}, filename,
    )
    return edit_output(f"Added {count} frames to {filename}", filename, execution, None, tool_name="add_frames")

async def set_frame_duration_all(filename: str = "", *, duration_ms: PositiveInt) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Set the duration of all frames in milliseconds.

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

async def set_layer_visibility(filename: str = "", *, layer_name: LayerRef, visible: bool = True) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Set layer visibility by name.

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
    """[Step 2: Edit — requires Step 1 project] Set layer opacity by name (0-255).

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
    """[Step 3: Inspect — requires Step 1 project] Read canvas, layer tree, frame durations and tag metadata as JSON."""
    filename = prepare_filename(filename)
    info = await read_sprite_info(filename)
    return ToolOutput(summary='Get sprite info completed', data=info, next=build_next_steps("get_sprite_info", arguments={"filename": filename}, data=info))


async def duplicate_frame_range(filename: str = "", *, start_frame: FrameIndex, end_frame: FrameIndex, times: PositiveInt = 1) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Duplicate a frame range and append copies to the end.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        start_frame: Starting frame index (1-based)
        end_frame: Ending frame index (1-based, inclusive)
        times: Number of times to append the range (default: 1)
    """
    filename = prepare_filename(filename)
    if times < 1:
        raise ToolError("Times must be >= 1")

    execution = await execute_edit_operation(
        "duplicate_frame_range", {"start_frame": start_frame, "end_frame": end_frame, "times": times,}, filename,
    )
    return edit_output(f"Duplicated frames {start_frame}-{end_frame} (x{times}) in {filename}", filename, execution, None)

async def set_cel_position(filename: str='', *, layer_name: LayerRef, frame_index: FrameIndex, x: int, y: int, create_if_missing: bool=False, source_frame_index: FrameIndex | None=None) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Set a cel's position in a specific layer and frame.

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
    """[Step 2: Edit — requires Step 1 project] Tween cel positions linearly across a frame range.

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
    return edit_output(f"Tweened cel positions on '{layer_name}' frames {start_frame}-{end_frame} in {filename}", filename, execution, None)

async def offset_cel_positions(filename: str = "", *, layer_name: LayerRef, start_frame: FrameIndex, end_frame: FrameIndex, dx: int, dy: int) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Offset cel positions by a delta across a frame range.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        layer_name: Layer name to target
        start_frame: Starting frame index (1-based)
        end_frame: Ending frame index (1-based, inclusive)
        dx: X delta in pixels
        dy: Y delta in pixels
    """
    filename = prepare_filename(filename)

    execution = await execute_edit_operation(
        "offset_cel_positions", {"layer_name": layer_name, "start_frame": start_frame, "end_frame": end_frame, "dx": dx,
         "dy": dy,}, filename,
    )
    return edit_output(f"Offset cel positions by ({dx}, {dy}) on '{layer_name}' frames {start_frame}-{end_frame} in {filename}", filename, execution, None)

async def create_cel(filename: str='', *, layer_name: LayerRef, frame_index: FrameIndex, x: int=0, y: int=0) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Create an empty cel on a layer/frame.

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
    """[Step 2: Edit — requires Step 1 project] Delete a cel on a layer/frame."""
    filename = prepare_filename(filename)

    execution = await execute_edit_operation(
        "clear_cel", {"frame_index": frame_index, "layer_name": layer_name,}, filename,
    )
    return edit_output(f"Cel cleared on '{layer_name}' frame {frame_index} in {filename}", filename, execution, frame_index)

async def copy_cel(filename: str = "", *, layer_name: LayerRef, source_frame: FrameIndex, target_frame: FrameIndex, replace: bool = True, create_target_frame: bool = True) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Copy a cel snapshot, optionally extending the timeline for its target.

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
    """[Step 2: Edit — requires Step 1 project] Copy all grouped and hidden cels; append when target_frame is omitted.

    Existing target durations and tags are preserved. An appended frame uses
    the source duration. overwrite=false fills only missing target cels.
    """
    filename = prepare_filename(filename)
    execution, destination_frame = await execute_edit_with_data(
        "copy_frame", {"source_frame": source_frame, "target_frame": target_frame, "overwrite": overwrite,}, int, filename=filename,
    )
    return edit_output(f"Frame {source_frame} copied to {destination_frame} in {filename}", filename, execution, destination_frame)

async def propagate_frame_to_range(filename: str = "", *, source_frame: FrameIndex, start_frame: FrameIndex, end_frame: FrameIndex, overwrite: bool = True) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Copy source cels throughout an inclusive frame range, preserving durations."""
    filename = prepare_filename(filename)
    execution = await execute_edit_operation(
        "propagate_frame_to_range", {"source_frame": source_frame, "start_frame": start_frame, "end_frame": end_frame,
         "overwrite": overwrite,}, filename,
    )
    return edit_output(f"Propagated frame {source_frame} to frames {start_frame}-{end_frame} in {filename}", filename, execution, None)

async def set_tag(filename: str = "", *, name: str, from_frame: FrameIndex, to_frame: FrameIndex, direction: str = "forward") -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Create or update an animation tag on the sprite.

    direction: forward | reverse | pingpong | pingpong_reverse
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
    return edit_output(f"Tag '{name}' set to frames {from_frame}-{to_frame} (direction={direction}) in {filename}", filename, execution, None)

async def propagate_cels(filename: str = "", *, layer_names: list[LayerRef], source_frame: FrameIndex, start_frame: FrameIndex, end_frame: FrameIndex, replace: bool = True) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Copy cels from a source frame to a range of frames for specific layers.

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
        f"for layers {layer_names} in {filename}", filename, execution, None)
    )

async def tween_cel_positions_eased(filename: str = "", *, layer_name: LayerRef, start_frame: FrameIndex, end_frame: FrameIndex, start_x: int, start_y: int, end_x: int, end_y: int, easing: str = "smoothstep", create_missing_cels: bool = False, source_frame_index: FrameIndex | None = None) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Tween cel positions with easing across a frame range."""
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
        f"in {filename}", filename, execution, None)
    )

async def oscillate_cel_positions(filename: str = "", *, layer_name: LayerRef, start_frame: FrameIndex, end_frame: FrameIndex, amplitude_x: int = 0, amplitude_y: int = 0, cycles: float = 1.0, phase_deg: float = 0.0, create_missing_cels: bool = False, source_frame_index: FrameIndex | None = None) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Oscillate cel positions across a frame range using a sine wave."""
    filename = prepare_filename(filename)


    execution = await execute_edit_operation(
        "oscillate_cel_positions", {"layer_name": layer_name, "start_frame": start_frame, "end_frame": end_frame,
         "amplitude_x": amplitude_x, "amplitude_y": amplitude_y, "cycles": cycles,
         "phase_deg": phase_deg, "create_missing_cels": create_missing_cels,
         "source_frame_index": source_frame_index,}, filename,
    )
    return (
        edit_output(f"Oscillated cel positions on '{layer_name}' frames {start_frame}-{end_frame} "
        f"in {filename}", filename, execution, None)
    )

async def tween_cel_opacity_eased(filename: str = "", *, layer_name: LayerRef, start_frame: FrameIndex, end_frame: FrameIndex, start_opacity: Byte, end_opacity: Byte, easing: str = "smoothstep", create_missing_cels: bool = False, source_frame_index: FrameIndex | None = None) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Tween cel opacity with easing across a frame range."""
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
        f"in {filename}", filename, execution, None)
    )

async def tween_cel_scale_eased(filename: str = "", *, layer_name: LayerRef, start_frame: FrameIndex, end_frame: FrameIndex, start_scale: float, end_scale: float, easing: str = "smoothstep", anchor: str = "center", replace: bool = True, create_missing_cels: bool = True, source_frame_index: FrameIndex | None = None) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Tween cel scale with easing across a frame range."""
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
        f"in {filename}", filename, execution, None)
    )


async def delete_frame(filename: str = "", *, frame_index: FrameIndex) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Delete a frame by index.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        frame_index: Frame index starting at 1
    """
    filename = prepare_filename(filename)

    execution = await execute_edit_operation(
        "delete_frame", {"frame_index": frame_index,}, filename,
    )
    return edit_output(f"Frame {frame_index} deleted from {filename}", filename, execution, frame_index)


async def delete_tag(filename: str = "", *, name: str) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Delete an animation tag by name.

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
    """[Step 2: Edit — requires Step 1 project] Set the opacity of a single cel (0-255).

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
