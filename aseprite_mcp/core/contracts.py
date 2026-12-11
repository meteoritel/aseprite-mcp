"""Shared input contracts and the successful MCP result envelope."""

from base64 import b64encode
from collections.abc import Mapping
import inspect
import re
from typing import Annotated, Any, Generic, TypedDict, TypeVar

from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.tools import Tool
from mcp.types import CallToolResult, ImageContent, TextContent
from pydantic import BaseModel, ConfigDict, Field, StrictInt, with_config

T = TypeVar("T")


class NextStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str
    step: int
    when: str
    args: dict[str, Any] = Field(default_factory=dict)


class ToolOutput(BaseModel, Generic[T]):
    summary: str
    data: T
    next: list[NextStep] = Field(default_factory=list)


def image_tool_result(output: ToolOutput, pngs: list[bytes]) -> CallToolResult:
    images = [ImageContent(type="image", mime_type="image/png", data=b64encode(png).decode("ascii")) for png in pngs]
    return CallToolResult(
        content=[TextContent(type="text", text=output.model_dump_json()), *images],
        structured_content=output.model_dump(mode="json"),
    )


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


Character = Annotated[str, Field(min_length=1, max_length=1)]
HexColor = Annotated[str, Field(pattern=r"^\s*#*(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\s*$")]
Palette = dict[Character, HexColor]
PositiveInt = Annotated[int, Field(ge=1)]
NonnegativeInt = Annotated[int, Field(ge=0)]
Byte = Annotated[int, Field(ge=0, le=255)]
FrameIndex = Annotated[int, Field(ge=1, description="External frame number, starting at 1.")]
LayerPath = Annotated[list[Annotated[str, Field(min_length=1)]], Field(min_length=1)]
LayerRef = Annotated[str | LayerPath, Field(description="A name or group path, or exact path segments from get_sprite_info. Use an array to distinguish a nested layer from a name containing '/'.")]


@with_config(ConfigDict(extra="forbid"))
class Point(TypedDict):
    x: Annotated[StrictInt, Field(description="Pixel x; sprite-global except for draw_on_tile, where it is tile-local.")]
    y: Annotated[StrictInt, Field(description="Pixel y; sprite-global except for draw_on_tile, where it is tile-local.")]


@with_config(ConfigDict(extra="forbid"))
class Pixel(Point):
    color: HexColor


@with_config(ConfigDict(extra="forbid"))
class TilePlacement(TypedDict):
    col: Annotated[StrictInt, Field(description="Tile grid column, starting at 0; not a pixel coordinate.")]
    row: Annotated[StrictInt, Field(description="Tile grid row, starting at 0; not a pixel coordinate.")]
    tile_index: Annotated[int, Field(ge=0)]


ColorMapping = with_config(ConfigDict(extra="forbid"))(
    TypedDict("ColorMapping", {"from": HexColor, "to": HexColor})
)


class Region(ContractModel):
    x: int = 0
    y: int = 0
    width: PositiveInt
    height: PositiveInt


class SpriteMapFields(ContractModel):
    layer_name: LayerRef
    frame_index: FrameIndex
    rows: Annotated[list[str], Field(min_length=1, description="Equal-width pixel rows, top to bottom.")]
    x: int = Field(default=0, description="Sprite-global x of the grid origin; may be negative for clipping.")
    y: int = Field(default=0, description="Sprite-global y of the grid origin; may be negative for clipping.")
    transparent: Character = Field(default=".", description="Character for cells to skip or erase.")
    mirror_x: bool = Field(default=False, description="Reflect within the grid width. Different colors at the same reflected position are an error.")
    mirror_y: bool = Field(default=False, description="Reflect within the grid height. Different colors at the same reflected position are an error.")
    erase_transparent: bool = Field(default=False, description="Erase transparent cells. By default they leave the current pixels in place.")
    create_if_missing: bool = Field(default=True, description="Create a missing top-level image layer or cel. Nested layers and target frames must already exist.")


class SpriteMapEdit(SpriteMapFields):
    palette: Annotated[Palette, Field(description="Single-character keys mapped to #RGB, #RGBA, #RRGGBB or #RRGGBBAA. The transparent character is reserved.")]


class BatchSpriteMapEdit(SpriteMapFields):
    palette: Palette | None = Field(default=None, description="Palette for this map. When omitted, use the batch palette. An explicit palette replaces it entirely.")


class SpriteLayerRule(ContractModel):
    name: str = Field(min_length=1, description="Name of the top-level image layer.")
    mapping: dict[Character, Character] = Field(description="Source grid character to palette character painted on this layer.")


class LayerGroupSpec(ContractModel):
    name: Annotated[str, Field(min_length=1, description="Name of the layer group.")]
    layers: Annotated[list[Annotated[str, Field(min_length=1)]], Field(default_factory=list, description="Child image layer names inside this group, ordered bottom to top.")]
    groups: Annotated[list["LayerGroupSpec"], Field(default_factory=list, description="Optional nested child layer groups, ordered bottom to top.")]


LayerGroupSpec.model_rebuild()


def _simplify_input_schema(node: Any) -> Any:
    """Collapse simple nullable `anyOf` branches into JSON Schema 2020-12 `type: [T, "null"]`."""
    if isinstance(node, list):
        return [_simplify_input_schema(item) for item in node]
    if not isinstance(node, dict):
        return node
    out = {key: _simplify_input_schema(value) for key, value in node.items()}
    any_of = out.get("anyOf")
    if isinstance(any_of, list) and len(any_of) == 2:
        non_null = [branch for branch in any_of if branch != {"type": "null"}]
        if len(non_null) == 1:
            branch = non_null[0]
            if (
                isinstance(branch, dict)
                and "$ref" not in branch
                and "anyOf" not in branch
                and isinstance(branch.get("type"), str)
            ):
                del out["anyOf"]
                for key, value in branch.items():
                    if key == "type":
                        out["type"] = [value, "null"]
                    elif key not in out:
                        out[key] = value
    return out


class ContractTool(Tool):
    """Keep SDK execution while rejecting fields the published schema does not accept."""

    @classmethod
    def from_function(cls, fn, **kwargs):
        tool = super().from_function(fn, **kwargs)
        tool.parameters = _simplify_input_schema(tool.parameters)
        tool.parameters["additionalProperties"] = False
        _, _, arguments = (inspect.getdoc(fn) or "").partition("\nArgs:")
        arguments = re.split(r"\n(?=\S)", arguments)[0]
        for entry in re.split(r"\n(?=    \w+(?:\([^)]*\))?:)", arguments.strip("\n")):
            name, separator, description = entry.strip().partition(":")
            name = name.split("(")[0].strip()
            field = tool.parameters.get("properties", {}).get(name)
            if separator and field is not None:
                existing = field.get("description", "")
                description = " ".join(description.split())
                field["description"] = description + (" " + existing if existing and existing != description else "")
        return tool

    def validate_example(self, arguments):
        unknown = arguments.keys() - self.parameters.get("properties", {}).keys()
        if unknown:
            raise ValueError(f"{self.name} example has unknown fields: {sorted(unknown)}")
        self.fn_metadata.arg_model.model_validate(arguments)

    async def run(self, arguments, context, convert_result=False):
        unknown = sorted(arguments.keys() - self.parameters.get("properties", {}).keys())
        if unknown:
            fields = ", ".join(self.parameters.get("properties", {}))
            raise ToolError(f"Error executing tool {self.name}: Unknown argument(s): {', '.join(unknown)}. Accepted fields: {fields}")
        result = await super().run(arguments, context, convert_result=False)
        if isinstance(result, ToolOutput) and not result.next:
            from .workflow import build_next_steps

            result.next = build_next_steps(self.name, arguments=arguments, data=result.data)
        if convert_result and not isinstance(result, CallToolResult):
            return self.fn_metadata.convert_result(result)
        return result
