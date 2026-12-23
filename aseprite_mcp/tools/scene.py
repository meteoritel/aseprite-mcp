from pathlib import Path
from typing import Annotated, Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ..core.contracts import ContractModel, FrameIndex, LayerPath, LayerSelection, NonEmptyStr, ToolOutput
from ..core.editing import edit_output, execute_edit_with_data, native_project_path, new_project_path
from ..core.results import EditReceipt
from ..core.state import anchor_created_project, prepare_filename

MissingPolicy = Literal["preserve", "clear", "error"]


class FrameTransfer(ContractModel):
    source_filename: str
    source_frame: int
    target_frame: int
    layer_path: LayerPath
    action: Literal["created", "replaced", "cleared", "skipped"]
    reason: str


class TimelineReceipt(EditReceipt):
    transfers: list[FrameTransfer]
    tag_name: str | None = None


class FrameSource(ContractModel):
    filename: NonEmptyStr
    frame_index: FrameIndex | None = None


async def copy_layers_between_sprites(
    *,
    source_filename: str = "",
    target_filename: NonEmptyStr,
    layer_names: LayerSelection,
    replace: bool = True,
    create_missing_frames: bool = True,
    source_frame_indices: Annotated[list[FrameIndex], Field(min_length=1)] | None = None,
    target_start_frame: FrameIndex | None = None,
    missing_layer: MissingPolicy = "preserve",
    missing_cel: MissingPolicy = "preserve",
) -> ToolOutput[EditReceipt | TimelineReceipt]:
    """Copy layers by name from a source sprite to a target sprite.

    Args:
        source_filename: Source .aseprite file (optional; defaults to the session's active file)
        target_filename: Target .aseprite file (must already exist)
        layer_names: Source leaf image layers, by legacy name or exact path array. Exact destination parents must already exist.
        source_frame_indices: Ordered source frames, defaults to all. Pass this or target_start_frame for range copying.
        target_start_frame: First destination (1-based, default 1 in mapped mode). Omit both selectors for same-number whole layers.
        missing_layer: In mapped mode preserve, clear or reject corresponding target cels if the source layer is absent.
        missing_cel: As for missing_layer, applied when the layer exists but its cel is absent.
        replace: Without frame selectors true clears entire matching layers. With selectors it replaces mapped cels only.
        create_missing_frames: Add frames to target if needed
    """
    source_filename = prepare_filename(source_filename)
    target_filename = prepare_filename(target_filename, anchor=False)

    if source_frame_indices is not None or target_start_frame is not None:
        if not replace and "clear" in (missing_layer, missing_cel):
            raise ToolError("clear requires replace=true")
        request = {
            "source": source_filename, "target": target_filename, "layer_names": layer_names,
            "replace": replace, "extend": create_missing_frames, "start": target_start_frame or 1,
            "missing_layer": missing_layer, "missing_cel": missing_cel,
        }
        if source_frame_indices is not None:
            request["frames"] = source_frame_indices
        execution, transfers = await execute_edit_with_data(
            "copy_mapped_frames", request, list[FrameTransfer], filename=source_filename, output_filename=target_filename,
        )
        receipt = TimelineReceipt(filename=target_filename, layer_paths=execution.layer_paths, transfers=transfers)
        return ToolOutput(summary=f"Mapped frames to {target_filename}", data=receipt)

    if missing_layer != "preserve" or missing_cel != "preserve":
        raise ToolError("Select source_frame_indices or target_start_frame for missing-data policies")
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

async def merge_sprites_as_frames(
    *, sources: Annotated[list[FrameSource], Field(min_length=1)], filename: NonEmptyStr,
    tag_name: str = "", palette_policy: Literal["strict", "first"] = "strict", overwrite: bool = False,
) -> ToolOutput[TimelineReceipt]:
    """Merge ordered native RGB projects into one editable timeline, keeping nested layers and missing cels.

    Args:
        sources: One filename per destination frame. Specify frame_index for multi-frame projects.
        filename: New native project.
        tag_name: Optional forward tag covering the merged timeline.
        palette_policy: Require matching ordered palettes or keep the first palette without changing RGB pixels.
        overwrite: Replace an existing destination after all frames match their source composites.
    """
    target = new_project_path(filename)
    selected = []
    for source in sources:
        path = native_project_path(prepare_filename(source.filename, anchor=False))
        if Path(path).resolve() == Path(target).resolve():
            raise ToolError(f"Output must differ from source {path}")
        selected.append({**source.model_dump(exclude_none=True), "filename": path})
    if Path(target).exists() and not overwrite:
        raise ToolError(f"Project already exists: {target}. Use overwrite=true to replace it")
    execution, transfers = await execute_edit_with_data(
        "merge_sprites_as_frames", {"sources": selected, "tag": tag_name, "palette": palette_policy},
        list[FrameTransfer], output_filename=target,
    )
    notice = anchor_created_project(target)
    receipt = TimelineReceipt(
        filename=target, transfers=transfers, layer_paths=execution.layer_paths, tag_name=tag_name or None,
    )
    return ToolOutput(summary=f"Merged {len(sources)} frames into {target} ({notice})", data=receipt)
