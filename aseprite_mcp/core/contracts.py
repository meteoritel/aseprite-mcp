"""Shared input contracts and the successful MCP result envelope."""

from base64 import b64encode
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
import inspect
import re
from typing import Annotated, Any, Generic, Literal, TypedDict, TypeVar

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
StoredPaletteColors = Annotated[list[HexColor], Field(min_length=1)]
PositiveInt = Annotated[int, Field(ge=1)]
NonnegativeInt = Annotated[int, Field(ge=0)]
Byte = Annotated[int, Field(ge=0, le=255)]
FrameIndex = Annotated[int, Field(ge=1, description="External frame number, starting at 1.")]
LastFrame = FrameIndex | Literal[0]
EXPORT_SCALE_MIN = 1
EXPORT_SCALE_MAX = 64
ExportScale = Annotated[int, Field(ge=EXPORT_SCALE_MIN, le=EXPORT_SCALE_MAX)]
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


def validate_export_scale(scale: int) -> None:
    if not EXPORT_SCALE_MIN <= scale <= EXPORT_SCALE_MAX:
        raise ToolError(f"scale must be between {EXPORT_SCALE_MIN} and {EXPORT_SCALE_MAX}")


@dataclass(frozen=True, slots=True)
class ExclusiveArguments:
    fields: tuple[str, ...]
    error: str
    required: bool = False
    empty_string_is_absent: str | None = None

    def select(self, arguments: Mapping[str, Any]) -> str | None:
        selected = []
        for field in self.fields:
            value = arguments.get(field)
            if value is not None and not (field == self.empty_string_is_absent and value == ""):
                selected.append(field)
        if len(selected) > 1 or (self.required and not selected):
            raise ToolError(self.error)
        return selected[0] if selected else None

    def schema(self) -> dict:
        present = []
        for field in self.fields:
            absent = {"type": "null"}
            if field == self.empty_string_is_absent:
                absent = {"enum": [None, ""]}
            present.append({"required": [field], "properties": {field: {"not": absent}}})
        if not self.required:
            present.append({"not": {"anyOf": present.copy()}})
        return {"oneOf": present}


CONTACT_SHEET_SOURCE = ExclusiveArguments(
    ("filenames", "frame_indices", "slice_names"),
    "Specify exactly one of filenames, frame_indices, or slice_names",
    required=True,
)
CONTACT_SHEET_FILE_PATHS = ExclusiveArguments(
    ("filenames", "filename"), "Do not pass filename together with filenames",
    empty_string_is_absent="filename",
)
REVIEW_LAYER_SELECTION = ExclusiveArguments(("layer_name", "layer_names"), "Choose either layer_name or layer_names")
REVIEW_BASELINE = ExclusiveArguments(("before", "before_id"), "Choose either before or before_id")
REVIEW_BATCH_BASELINE = ExclusiveArguments(("before", "layer_names"), "Use before_id with layer_names")


_SCHEMA_MAPS = {"$defs", "properties", "patternProperties", "dependentSchemas"}
_SCHEMA_LISTS = {"allOf", "anyOf", "oneOf", "prefixItems"}
_SCHEMA_CHILDREN = {
    "additionalProperties", "contains", "else", "if", "items", "not", "propertyNames", "then",
}
_NULLABLE_CONSTRAINTS = {
    "type", "properties", "required", "additionalProperties", "items", "propertyNames", "pattern",
    "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "minLength",
    "maxLength", "minItems", "maxItems", "minProperties", "maxProperties", "description",
}


def _schema_nodes(schema: Any) -> Iterator[dict]:
    if not isinstance(schema, dict):
        return
    yield schema
    for keyword, children in schema.items():
        if keyword in _SCHEMA_MAPS:
            for child in children.values():
                yield from _schema_nodes(child)
        elif keyword in _SCHEMA_LISTS:
            for child in children:
                yield from _schema_nodes(child)
        elif keyword in _SCHEMA_CHILDREN:
            yield from _schema_nodes(children)


def _compact_schema(schema: dict) -> dict:
    """Inline single-use leaf definitions and retain shared or recursive references."""
    references = Counter(node["$ref"] for node in _schema_nodes(schema) if "$ref" in node)
    definitions = schema.get("$defs", {})
    inline = {}
    for name, definition in definitions.items():
        ref = f"#/$defs/{name}"
        if references[ref] == 1 and all("$ref" not in node for node in _schema_nodes(definition)):
            inline[ref] = definition
    used_refs = set()

    def compact(node):
        if not isinstance(node, dict):
            return node
        if (ref := node.get("$ref")) in inline:
            siblings = {key: value for key, value in node.items() if key not in {"$ref", "title"}}
            definition = inline[ref]
            if (siblings.keys() & definition.keys()) <= {"description"}:
                used_refs.add(ref)
                node = definition | siblings

        output = {}
        for keyword, value in node.items():
            if keyword in {"title", "discriminator"}:
                continue
            if keyword in _SCHEMA_MAPS:
                value = {name: compact(child) for name, child in value.items()}
            elif keyword in _SCHEMA_LISTS:
                value = [compact(child) for child in value]
            elif keyword in _SCHEMA_CHILDREN:
                value = compact(value)
            output[keyword] = value

        branches = output.get("anyOf", [])
        if len(branches) != 2 or {"type": "null"} not in branches:
            return output
        typed = branches[0] if branches[1] == {"type": "null"} else branches[1]
        if (
            isinstance(typed, dict)
            and isinstance(typed.get("type"), str)
            and typed["type"] != "null"
            and typed.keys() <= _NULLABLE_CONSTRAINTS
            and (typed.keys() & output.keys()) <= {"description"}
        ):
            del output["anyOf"]
            output = typed | output | {"type": [typed["type"], "null"]}
        return output

    compacted = compact(schema)
    if definitions:
        retained = {
            name: definition for name, definition in compacted["$defs"].items()
            if f"#/$defs/{name}" not in used_refs
        }
        if retained:
            compacted["$defs"] = retained
        else:
            del compacted["$defs"]
    return compacted


LISTED_OUTPUT_SCHEMA = _compact_schema(ToolOutput[Any].model_json_schema())


def _documented_arguments(docstring: str) -> tuple[str, dict[str, str]]:
    description, section, arguments = docstring.partition("\nArgs:")
    if not section:
        return description, {}

    arguments, *remaining_sections = re.split(r"\n(?=\S)", arguments, maxsplit=1)
    if remaining_sections:
        description = description.rstrip() + "\n\n" + remaining_sections[0]

    descriptions = {}
    entries = re.split(r"\n(?=    \w+(?: *\([^\n]*\))?:)", arguments)
    for entry in entries:
        heading, separator, content = entry.strip().partition(":")
        if separator:
            name = heading.split("(")[0].strip()
            descriptions[name] = " ".join(content.split())
    return description.rstrip(), descriptions


class ContractTool(Tool):
    """Keep SDK execution while rejecting fields the published schema does not accept."""

    @classmethod
    def from_function(cls, fn, *, exclusive_arguments: tuple[ExclusiveArguments, ...] = (), **kwargs):
        tool = super().from_function(fn, **kwargs)
        tool.parameters = _compact_schema(tool.parameters)
        tool.parameters["additionalProperties"] = False
        if exclusive_arguments:
            tool.parameters.setdefault("allOf", []).extend(choice.schema() for choice in exclusive_arguments)
        docstring = inspect.cleandoc(tool.description)
        tool.description, descriptions = _documented_arguments(docstring)
        for name, field in tool.parameters.get("properties", {}).items():
            if description := descriptions.get(name):
                field["description"] = description
        return tool

    def validate_example(self, arguments):
        unknown = arguments.keys() - self.parameters.get("properties", {}).keys()
        if unknown:
            raise ValueError(f"{self.name} example has unknown fields: {sorted(unknown)}")
        self.fn_metadata.validate_arguments(arguments)

    async def run(self, arguments, context, convert_result=False):
        unknown = sorted(arguments.keys() - self.parameters.get("properties", {}).keys())
        if unknown:
            fields = ", ".join(self.parameters.get("properties", {}))
            raise ToolError(f"Error executing tool {self.name}: Unknown argument(s): {', '.join(unknown)}. Accepted fields: {fields}")
        return await super().run(arguments, context, convert_result=convert_result)
