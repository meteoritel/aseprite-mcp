"""Shared input contracts and the successful MCP result envelope."""

from base64 import b64encode
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property
import inspect
import json
from ntpath import isreserved
from pathlib import Path
import re
from typing import Annotated, Any, Generic, Literal, TypedDict, TypeVar

from mcp.server.mcpserver.exceptions import ResourceError, ToolError, UnexpectedResourceError, UnexpectedToolError
from mcp.server.mcpserver.tools import Tool
from mcp.shared.exceptions import MCPError
from mcp.types import CallToolResult, ImageContent, TextContent
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictInt, TypeAdapter, ValidationError, field_validator, with_config

T = TypeVar("T")


class NextStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str
    step: int
    when: str
    args: dict[str, Any] = Field(default_factory=dict)
    missing_args: list[str] = Field(default_factory=list, exclude_if=lambda fields: not fields)


class ToolOutput(BaseModel, Generic[T]):
    summary: str
    data: T
    next: list[NextStep] = Field(default_factory=list)
    notice: str | None = Field(default=None, exclude_if=lambda text: text is None)


def image_tool_result(output: ToolOutput, pngs: list[bytes]) -> CallToolResult:
    images = [ImageContent(type="image", mime_type="image/png", data=b64encode(png).decode("ascii")) for png in pngs]
    return CallToolResult(
        content=[TextContent(type="text", text=output.model_dump_json()), *images],
        structured_content=output.model_dump(mode="json"),
    )


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


NonEmptyStr = Annotated[str, Field(min_length=1)]
Character = Annotated[str, Field(min_length=1, max_length=1)]
HexColor = Annotated[str, Field(pattern=r"^\s*#*(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\s*$")]
Palette = dict[Character, HexColor]
StoredPaletteColors = Annotated[list[HexColor], Field(min_length=1)]
PositiveInt = Annotated[int, Field(ge=1)]
NonnegativeInt = Annotated[int, Field(ge=0)]
Byte = Annotated[int, Field(ge=0, le=255)]
FrameIndex = Annotated[int, Field(ge=1, description="External frame number, starting at 1.")]
# Literal compares by equality, so even strict JSON validation would match False and 0.0 to 0.
STRICT_INTEGER_LITERAL = BeforeValidator(TypeAdapter(StrictInt).validate_python)
LastFrame = FrameIndex | Annotated[Literal[0], STRICT_INTEGER_LITERAL]
EXPORT_SCALE_MIN = 1
EXPORT_SCALE_MAX = 64
ExportScale = Annotated[int, Field(ge=EXPORT_SCALE_MIN, le=EXPORT_SCALE_MAX)]
LayerPath = Annotated[list[NonEmptyStr], Field(min_length=1)]
LayerRef = Annotated[str | LayerPath, Field(description="A name or group path, or exact path segments from get_sprite_info. Use an array to distinguish a nested layer from a name containing '/'.")]
LayerSelection = Annotated[list[LayerRef], Field(min_length=1)]


@with_config(ConfigDict(extra="forbid"))
class Point(TypedDict):
    x: Annotated[StrictInt, Field(description="Pixel x; sprite-global except for draw_on_tile, where it is tile-local.")]
    y: Annotated[StrictInt, Field(description="Pixel y; sprite-global except for draw_on_tile, where it is tile-local.")]


@with_config(ConfigDict(extra="forbid"))
class Pixel(Point):
    color: HexColor


Pixels = Annotated[list[Pixel], Field(min_length=1)]


@with_config(ConfigDict(extra="forbid"))
class TilePlacement(TypedDict):
    col: Annotated[StrictInt, Field(ge=0, description="Tile grid column, starting at 0; not a pixel coordinate.")]
    row: Annotated[StrictInt, Field(ge=0, description="Tile grid row, starting at 0; not a pixel coordinate.")]
    tile_index: Annotated[StrictInt, Field(ge=0)]


ColorMapping = with_config(ConfigDict(extra="forbid"))(
    TypedDict("ColorMapping", {"from": HexColor, "to": HexColor})
)


class Region(ContractModel):
    x: int = 0
    y: int = 0
    width: PositiveInt
    height: PositiveInt


class GuiSpriteTarget(ContractModel):
    slice_name: str = Field(min_length=1, description="Exact Aseprite slice name.")
    resource_path: str = Field(description="Lowercase Minecraft GUI sprite path, with optional subdirectories and no .png suffix.")

    @field_validator("resource_path")
    @classmethod
    def validate_resource_path(cls, resource_path: str) -> str:
        if resource_path.endswith(".png") or any(
            not re.fullmatch(r"[a-z0-9._-]+", segment) or segment in (".", "..") or isreserved(segment)
            for segment in resource_path.split("/")
        ):
            raise ValueError("Invalid Minecraft GUI sprite resource path")
        return resource_path

    def output_paths(self, directory: Path) -> tuple[Path, Path]:
        return directory / f"{self.resource_path}.png", directory / f"{self.resource_path}.png.mcmeta"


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
    slice_name: NonEmptyStr | None = Field(default=None, description="Origin and clip to this slice. x/y become slice-local.")
    palette: Palette | None = Field(default=None, description="Palette for this map. When omitted, use the batch palette. An explicit palette replaces it entirely.")


class SpriteLayerRule(ContractModel):
    name: str = Field(min_length=1, description="Name of the top-level image layer.")
    mapping: dict[Character, Character] = Field(description="Source grid character to palette character painted on this layer.")


class LayerGroupSpec(ContractModel):
    name: Annotated[str, Field(min_length=1, description="Name of the layer group.")]
    layers: Annotated[list[Annotated[str, Field(min_length=1)]], Field(default_factory=list, description="Child image layer names inside this group, ordered bottom to top.")]
    groups: Annotated[list["LayerGroupSpec"], Field(
        default_factory=list,
        description="Child groups ordered bottom to top. Deeper entries use the same name, layers and groups fields.",
    )]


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


OFFSET_LAYER_SELECTION = ExclusiveArguments(
    fields=("layer_name", "layer_names"),
    error="Specify exactly one of layer_name or layer_names",
    required=True,
)


CONTACT_SHEET_SOURCE = ExclusiveArguments(
    ("filenames", "frame_indices", "slice_names"),
    "Specify exactly one of filenames, frame_indices, or slice_names",
    required=True,
)
CONTACT_SHEET_FILE_PATHS = ExclusiveArguments(
    ("filenames", "filename"), "Do not pass filename together with filenames",
    empty_string_is_absent="filename",
)
CONTACT_SHEET_SIZE = ExclusiveArguments(("scale", "panel_size"), "Choose either scale or panel_size")
REVIEW_LAYER_SELECTION = ExclusiveArguments(("layer_name", "layer_names"), "Choose either layer_name or layer_names")
REVIEW_BASELINE = ExclusiveArguments(("before", "before_id"), "Choose either before or before_id")
REVIEW_BATCH_BASELINE = ExclusiveArguments(("before", "layer_names"), "Use before_id with layer_names")
TEXTURE_FRAME_SELECTION = ExclusiveArguments(
    ("frame_index", "tag_name"), "Select either frame_index or tag_name", empty_string_is_absent="tag_name",
)
STATIC_NAMES = ExclusiveArguments(
    ("filename_pattern", "filenames"), "Specify exactly one of filename_pattern or filenames", required=True,
)
STATIC_SELECTION = ExclusiveArguments(
    ("frame_index", "frame_indices", "tag_name", "slice_names"),
    "Choose one of frame_index, frame_indices, tag_name or slice_names", empty_string_is_absent="tag_name",
)
GIF_FRAME_SELECTION = (
    ExclusiveArguments(("tag_name", "start_frame"), "Choose either tag_name or start_frame", empty_string_is_absent="tag_name"),
    ExclusiveArguments(("tag_name", "end_frame"), "Choose either tag_name or end_frame", empty_string_is_absent="tag_name"),
)


_SCHEMA_MAPS = {"properties", "patternProperties", "dependentSchemas"}
_SCHEMA_LISTS = {"allOf", "anyOf", "oneOf", "prefixItems"}
_SCHEMA_CHILDREN = {
    "additionalProperties", "contains", "else", "if", "items", "not", "propertyNames", "then",
}
_NULLABLE_CONSTRAINTS = {
    "type", "properties", "required", "additionalProperties", "items", "propertyNames", "pattern",
    "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "minLength",
    "maxLength", "minItems", "maxItems", "minProperties", "maxProperties", "description",
}
_RECURSIVE_REFERENCE_DEPTH = 2


def _compact_nullable(schema: dict) -> dict:
    branches = schema.get("anyOf", [])
    if len(branches) != 2 or {"type": "null"} not in branches:
        return schema
    typed = branches[0] if branches[1] == {"type": "null"} else branches[1]
    if (
        isinstance(typed, dict)
        and isinstance(typed.get("type"), str)
        and typed["type"] != "null"
        and typed.keys() <= _NULLABLE_CONSTRAINTS
        and (typed.keys() & schema.keys()) <= {"description"}
    ):
        siblings = schema.copy()
        del siblings["anyOf"]
        return typed | siblings | {"type": [typed["type"], "null"]}
    return schema


def _publish_schema(schema: dict) -> dict:
    """Inline Pydantic's local definitions for clients that cannot resolve references."""
    definitions = {f"#/$defs/{name}": definition for name, definition in schema.get("$defs", {}).items()}

    def publish(node: dict, active_refs: tuple[str, ...]) -> dict:
        constraints = {}
        for keyword, value in node.items():
            if keyword in {"$defs", "$ref", "title", "discriminator"}:
                continue
            if keyword in _SCHEMA_MAPS:
                value = {name: publish(child, active_refs) for name, child in value.items()}
            elif keyword in _SCHEMA_LISTS:
                value = [publish(child, active_refs) for child in value]
            elif keyword in _SCHEMA_CHILDREN and isinstance(value, dict):
                value = publish(value, active_refs)
            constraints[keyword] = value

        ref = node.get("$ref")
        if ref is None:
            return _compact_nullable(constraints)

        definition = definitions[ref]
        if active_refs.count(ref) < _RECURSIVE_REFERENCE_DEPTH:
            expanded = publish(definition, (*active_refs, ref))
        else:
            # The finite public tree describes the first two levels. Pydantic checks deeper objects.
            expanded = {"type": definition["type"]}

        overlapping = (expanded.keys() & constraints.keys()) - {"description", "default"}
        if overlapping:
            return {"allOf": [expanded, constraints]}
        return _compact_nullable(expanded | constraints)

    return publish(schema, ())


LISTED_OUTPUT_SCHEMA = _publish_schema(ToolOutput[Any].model_json_schema())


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


class ContractValidationIssue(ContractModel):
    field: str
    code: str
    message: str
    allowed: str | None = None


class ContractValidationPayload(ContractModel):
    write_status: Literal["not_started"] = "not_started"
    stage: Literal["validation"] = "validation"
    tool: str
    issues: list[ContractValidationIssue]


class ContractValidationError(ToolError):
    """Structured pre-write argument validation error carrying write_status='not_started'."""

    def __init__(self, message: str, payload: ContractValidationPayload):
        super().__init__(message)
        self.payload = payload


def _format_error_location(loc: tuple[object, ...]) -> str:
    return ".".join(str(part) for part in loc) if loc else "<arguments>"


def _allowed_constraint(error: Mapping[str, Any]) -> str | None:
    ctx = error.get("ctx")
    if not isinstance(ctx, Mapping):
        return None
    parts = []
    for key, label in (
        ("ge", ">="), ("gt", ">"), ("le", "<="), ("lt", "<"),
        ("min_length", "min_length="), ("max_length", "max_length="),
    ):
        if key in ctx:
            parts.append(f"{label}{ctx[key]}")
    if "expected" in ctx:
        parts.append(str(ctx["expected"]))
    return ", ".join(parts) if parts else None


class ContractTool(Tool):
    """Validate catalog examples and tool calls against the same JSON contract."""

    exclusive_arguments: tuple[ExclusiveArguments, ...] = Field(default=(), exclude=True)

    @cached_property
    def discovery_output_schema(self) -> dict | None:
        schema = self.output_schema
        return _publish_schema(schema) if schema is not None else None

    @classmethod
    def from_function(cls, fn, *, exclusive_arguments: tuple[ExclusiveArguments, ...] = (), **kwargs):
        tool = super().from_function(fn, **kwargs)
        tool.exclusive_arguments = exclusive_arguments
        tool.parameters = _publish_schema(tool.parameters)
        tool.parameters["additionalProperties"] = False
        docstring = inspect.cleandoc(tool.description)
        tool.description, descriptions = _documented_arguments(docstring)
        properties = tool.parameters.get("properties", {})
        for name, field in properties.items():
            if description := descriptions.get(name):
                field["description"] = description
        for choice in exclusive_arguments:
            for name in choice.fields:
                field = properties[name]
                field["description"] = f"{field['description']} {choice.error.rstrip('.')}."
        return tool

    def _validation_error(self, message: str, issues: list[ContractValidationIssue]) -> ContractValidationError:
        payload = ContractValidationPayload(tool=self.name, issues=issues)
        return ContractValidationError(
            f"Error executing tool {self.name}: {message} (write_status=not_started)",
            payload,
        )

    def _validate_arguments(self, arguments: dict[str, Any]) -> dict[str, Any]:
        properties = self.parameters["properties"]
        unknown = sorted(arguments.keys() - properties.keys())
        if unknown:
            accepted = ", ".join(properties)
            message = f"Unknown argument(s): {', '.join(unknown)}. Accepted fields: {accepted}"
            issues = [
                ContractValidationIssue(
                    field=field_name, code="unknown_argument", message="Unknown argument", allowed=accepted or "none",
                )
                for field_name in unknown
            ]
            raise self._validation_error(message, issues)

        # SDK pre-parsing would reinterpret literal names such as "null" as JSON values.
        try:
            wire = json.dumps(arguments, allow_nan=False)
        except ValueError as exc:
            issue = ContractValidationIssue(
                field="<arguments>", code="non_finite_number", message=str(exc), allowed="finite JSON numbers",
            )
            raise self._validation_error(str(exc), [issue]) from exc

        try:
            parsed = self.fn_metadata.arg_model.model_validate_json(wire, strict=True)
        except ValidationError as exc:
            issues = [
                ContractValidationIssue(
                    field=_format_error_location(error["loc"]),
                    code=error["type"],
                    message=error["msg"],
                    allowed=_allowed_constraint(error),
                )
                for error in exc.errors()
            ]
            raise self._validation_error(str(exc), issues) from exc

        validated = parsed.model_dump_one_level()
        for rule in self.exclusive_arguments:
            try:
                rule.select(validated)
            except ToolError as exc:
                requirement = "exactly one of" if rule.required else "at most one of"
                issue = ContractValidationIssue(
                    field=", ".join(rule.fields),
                    code="exclusive_arguments",
                    message=str(exc),
                    allowed=f"{requirement} {', '.join(rule.fields)}",
                )
                raise self._validation_error(str(exc), [issue]) from exc
        return validated

    def validate_example(self, arguments: dict[str, Any]) -> None:
        try:
            self._validate_arguments(arguments)
        except (ValueError, ToolError) as exc:
            raise ValueError(f"Invalid example for {self.name}: {exc}") from exc

    async def run(self, arguments, context, convert_result=False):
        try:
            validated = self._validate_arguments(arguments)
        except (MCPError, ContractValidationError):
            raise
        except (ValueError, ToolError) as exc:
            raise ToolError(f"Error executing tool {self.name}: {exc}") from exc
        except Exception as exc:
            raise UnexpectedToolError(f"Error executing tool {self.name}") from exc

        try:
            injected = {self.context_kwarg: context} if self.context_kwarg is not None else {}
            result = await self.fn_metadata.call_fn(self.fn, self.is_async, validated, injected)
            return self.fn_metadata.convert_result(result) if convert_result else result
        except (MCPError, ContractValidationError):
            raise
        except (UnexpectedToolError, UnexpectedResourceError) as exc:
            raise UnexpectedToolError(f"Error executing tool {self.name}: {exc}") from exc
        except (ToolError, ResourceError) as exc:
            raise ToolError(f"Error executing tool {self.name}: {exc}") from exc
        except Exception as exc:
            raise UnexpectedToolError(f"Error executing tool {self.name}") from exc
