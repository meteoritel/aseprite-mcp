from mcp.server.mcpserver.exceptions import ToolError

from ..core.contracts import LayerRef, PositiveInt, ToolOutput
from ..core.editing import edit_output, execute_edit_operation
from ..core.results import EditReceipt
from ..core.state import prepare_filename

_BLEND_MODES = {
    "normal": "NORMAL",
    "darken": "DARKEN",
    "multiply": "MULTIPLY",
    "color_burn": "COLOR_BURN",
    "lighten": "LIGHTEN",
    "screen": "SCREEN",
    "color_dodge": "COLOR_DODGE",
    "addition": "ADDITION",
    "overlay": "OVERLAY",
    "soft_light": "SOFT_LIGHT",
    "hard_light": "HARD_LIGHT",
    "difference": "DIFFERENCE",
    "exclusion": "EXCLUSION",
    "subtract": "SUBTRACT",
    "divide": "DIVIDE",
    "hue": "HSL_HUE",
    "saturation": "HSL_SATURATION",
    "color": "HSL_COLOR",
    "luminosity": "HSL_LUMINOSITY",
}


async def delete_layer(filename: str = "", *, layer_name: LayerRef) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Delete a layer by name.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        layer_name: Name of the layer to delete
    """
    filename = prepare_filename(filename)

    execution = await execute_edit_operation(
        "delete_layer",
        {"layer_name": layer_name},
        filename,
    )
    return edit_output(f"Layer '{layer_name}' deleted from {filename}", filename, execution, None)


async def rename_layer(filename: str = "", *, layer_name: LayerRef, new_name: str) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Rename a layer.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        layer_name: Current layer name
        new_name: New layer name
    """
    filename = prepare_filename(filename)
    if not new_name:
        raise ToolError("New name cannot be empty")

    execution = await execute_edit_operation(
        "rename_layer",
        {"layer_name": layer_name, "new_name": new_name},
        filename,
    )
    return edit_output(f"Layer '{layer_name}' renamed to '{new_name}' in {filename}", filename, execution, None)


async def duplicate_layer(filename: str = "", *, layer_name: LayerRef, new_name: str = "", group: LayerRef = "") -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Duplicate a layer with all its cels across every frame.

    The copy inherits the source's opacity and blend mode. By default it is
    placed directly above the source layer; pass `group` to place it inside a
    group instead. To copy layers across different `.aseprite` projects, use
    `call_tool("copy_layers_between_sprites", ...)` (inspect schema via `search_tools`).

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        layer_name: Layer to duplicate, by name or "group/subgroup/layer" path
        new_name: Name for the copy (default: "<layer_name> copy")
        group: Optional group to place the copy inside, by name or
            "group/subgroup" path (default: directly above the source)
    """
    filename = prepare_filename(filename)

    final_name = new_name or f"{layer_name[-1] if isinstance(layer_name, list) else layer_name} copy"
    execution = await execute_edit_operation(
        "duplicate_layer",
        {"layer_name": layer_name, "new_name": final_name, "group": group},
        filename,
    )
    location = f" inside group '{group}'" if group else ""
    return edit_output(f"Layer '{layer_name}' duplicated as '{final_name}'{location} in {filename}", filename, execution, None)


async def reorder_layer(filename: str = "", *, layer_name: LayerRef, position: PositiveInt) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Move a layer to a new position in the layer stack.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        layer_name: Layer to move
        position: Target stack position, 1-based where 1 is the bottom layer
    """
    filename = prepare_filename(filename)
    if position < 1:
        raise ToolError("Position must be >= 1")

    execution = await execute_edit_operation(
        "reorder_layer",
        {"layer_name": layer_name, "position": position},
        filename,
    )
    return edit_output(f"Layer '{layer_name}' moved to position {position} in {filename}", filename, execution, None)


async def set_layer_blend_mode(filename: str = "", *, layer_name: LayerRef, mode: str) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Set a layer's blend mode.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        layer_name: Layer to modify
        mode: One of: normal, darken, multiply, color_burn, lighten, screen,
            color_dodge, addition, overlay, soft_light, hard_light,
            difference, exclusion, subtract, divide, hue, saturation,
            color, luminosity
    """
    filename = prepare_filename(filename)

    blend = _BLEND_MODES.get(mode.lower())
    if blend is None:
        raise ToolError(f"Unknown blend mode '{mode}'. Valid modes: {', '.join(sorted(_BLEND_MODES))}")

    execution = await execute_edit_operation(
        "set_layer_blend_mode",
        {"layer_name": layer_name, "blend": blend},
        filename,
    )
    return edit_output(f"Layer '{layer_name}' blend mode set to {mode} in {filename}", filename, execution, None)


async def merge_layer_down(filename: str = "", *, layer_name: LayerRef) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Merge a layer into the layer directly below it.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        layer_name: Layer to merge down (must not be the bottom layer)
    """
    filename = prepare_filename(filename)

    execution = await execute_edit_operation(
        "merge_layer_down",
        {"layer_name": layer_name},
        filename,
    )
    return edit_output(f"Layer '{layer_name}' merged down in {filename}", filename, execution, None)


async def flatten_sprite(filename: str = "") -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Flatten all layers into a single layer.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
    """
    filename = prepare_filename(filename)

    execution = await execute_edit_operation(
        "flatten_sprite",
        {},
        filename,
    )
    return edit_output(f"Sprite flattened in {filename}", filename, execution, None)
