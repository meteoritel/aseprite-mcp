from pathlib import Path
from typing import Annotated, Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ..core.contracts import (
    MAX_SHEET_ITEMS, ContractModel, FrameIndex, LayerPath, LayerSelection, NextStep, NonEmptyStr, ToolOutput,
)
from ..core.editing import execute_edit_with_data, native_project_path, new_project_path
from ..core.file_publication import existing_target, input_file, observe_target
from ..core.results import EditReceipt
from ..core.state import anchor_created_project, prepare_filename
from ..core.workflow import next_step, safe_next

MissingPolicy = Literal["preserve", "clear", "error"]


def _timeline_transfer_next(receipt: "TimelineReceipt") -> list[NextStep]:
    frames = list(dict.fromkeys(transfer.target_frame for transfer in receipt.transfers))
    return [
        next_step(
            "review_contact_sheet",
            when="compare the destination frames",
            args={"filename": receipt.filename, "frame_indices": frames[start:start + MAX_SHEET_ITEMS]},
        )
        for start in range(0, len(frames), MAX_SHEET_ITEMS)
    ]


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
    target_start_frame: FrameIndex = 1,
    missing_layer: MissingPolicy = "preserve",
    missing_cel: MissingPolicy = "preserve",
) -> ToolOutput[TimelineReceipt]:
    """Copy selected image layers into consecutive frames of an existing project.

    Args:
        source_filename: Native source project. Defaults to the active file.
        target_filename: Existing native destination with the same color mode.
        layer_names: Leaf layers by name or exact path. Destination parent groups must exist.
        source_frame_indices: Source frames in copy order. Omit to copy the whole timeline.
        target_start_frame: First destination frame, starting at 1.
        missing_layer: Preserve, clear or reject mapped cels for an absent source layer.
        missing_cel: Preserve, clear or reject mapped cels for an absent source cel.
        replace: Replace occupied mapped cels. Set false to fill only empty cels.
        create_missing_frames: Extend the destination with empty frames when needed.
    """
    if not replace and "clear" in (missing_layer, missing_cel):
        raise ToolError("clear requires replace=true")
    source_filename = prepare_filename(source_filename)
    target_filename = prepare_filename(target_filename, anchor=False)

    request = {
        "source": source_filename, "target": target_filename, "layer_names": layer_names,
        "replace": replace, "extend": create_missing_frames, "start": target_start_frame,
        "missing_layer": missing_layer, "missing_cel": missing_cel,
        "frames": source_frame_indices,
    }
    execution, transfers = await execute_edit_with_data(
        "copy_mapped_frames", request, list[FrameTransfer], filename=source_filename,
        destination=existing_target(Path(target_filename), "target_filename"),
        inputs=[input_file(Path(source_filename), "source_filename")],
    )
    receipt = TimelineReceipt(filename=target_filename, layer_paths=execution.layer_paths, transfers=transfers)
    return ToolOutput(
        summary=f"Mapped frames to {target_filename}",
        data=receipt,
        next=safe_next(_timeline_transfer_next, receipt),
    )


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
    destination = observe_target(Path(target), "filename", overwrite=overwrite)
    inputs = []
    selected = []
    for index, source in enumerate(sources):
        path = native_project_path(prepare_filename(source.filename, anchor=False))
        inputs.append(input_file(Path(path), f"sources[{index}].filename"))
        selected.append({**source.model_dump(exclude_none=True), "filename": path})
    execution, transfers = await execute_edit_with_data(
        "merge_sprites_as_frames", {"sources": selected, "tag": tag_name, "palette": palette_policy},
        list[FrameTransfer], destination=destination, inputs=inputs,
    )
    notice = anchor_created_project(target)
    receipt = TimelineReceipt(
        filename=target, transfers=transfers, layer_paths=execution.layer_paths, tag_name=tag_name or None,
    )
    return ToolOutput(
        summary=f"Merged {len(sources)} frames into {target} ({notice})",
        data=receipt,
        next=safe_next(_timeline_transfer_next, receipt),
    )
