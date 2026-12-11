from mcp.server.mcpserver.exceptions import ToolError

from ..core.contracts import LayerRef, ToolOutput
from ..core.editing import edit_output, execute_edit_with_data
from ..core.results import EditReceipt
from ..core.state import prepare_filename

async def copy_layers_between_sprites(
    *,
    source_filename: str = "",
    target_filename: str,
    layer_names: list[LayerRef],
    replace: bool = True,
    create_missing_frames: bool = True
) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires existing Step 1 source and target projects] Copy layers by name from a source sprite to a target sprite.

    Args:
        source_filename: Source .aseprite file (optional; defaults to the session's active file)
        target_filename: Target .aseprite file (must already exist)
        layer_names: Source leaf image layers, by legacy name or exact path array. Exact destination parents must already exist.
        replace: Overwrite existing cels in target layers
        create_missing_frames: Add frames to target if needed
    """
    source_filename = prepare_filename(source_filename)
    target_filename = prepare_filename(target_filename, anchor=False)
    if not layer_names:
        raise ToolError("Layer names list cannot be empty")

    execution, missing_layers = await execute_edit_with_data(
        "copy_layers_between_sprites",
        {"target": target_filename, "layer_names": layer_names,
         "replace": replace, "create_missing_frames": create_missing_frames},
        list[str], filename=source_filename, output_filename=target_filename,
    )
    missing = ", ".join(missing_layers)
    msg = f"Layers copied from {source_filename} to {target_filename}"
    if missing:
        msg += f" (skipped missing layers: {missing})"
    return edit_output(msg, target_filename, execution, None)
