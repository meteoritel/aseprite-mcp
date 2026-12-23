"""Rasterize ordered polygons and paths on one native project frame."""

from typing import Annotated, Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from .colors import parse_hex_color
from .contracts import ContractModel, LayerRef, Point
from .editing import EditExecution, execute_edit_with_data


class _GeometryTarget(ContractModel):
    layer_name: LayerRef
    color: str = "#000000"
    create_if_missing: bool = True


class PolygonOperation(_GeometryTarget):
    kind: Literal["polygon"]
    points: Annotated[list[Point], Field(min_length=3)]
    fill: bool = False


class PathOperation(_GeometryTarget):
    kind: Literal["path"]
    points: Annotated[list[Point], Field(min_length=2)]
    thickness: int = 1


type GeometryOperation = Annotated[PolygonOperation | PathOperation, Field(discriminator="kind")]


async def apply_geometry(
    filename: str, frame_index: int, operations: list[GeometryOperation], slice_name: str | None,
) -> tuple[EditExecution, int]:
    compiled = []
    for index, operation in enumerate(operations):
        rgba = parse_hex_color(operation.color)
        if rgba is None:
            raise ToolError(f"operations[{index}].color: invalid color {operation.color!r}")
        compiled.append(dict(operation, color=rgba))
    return await execute_edit_with_data(
        "draw_geometry", {"frame_index": frame_index, "operations": compiled, "slice_name": slice_name},
        int, filename=filename,
    )
