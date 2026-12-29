"""Discover the complete tool catalog and define the public call_tool contract."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field, JsonValue

from .core.contracts import ContractModel, ContractTool, NextStep, ToolOutput
from .tool_catalog import TOOL_CATALOG, Effect, ToolInvocation, ToolSpec
from .tool_search import MatchKind, SearchEntry, rank_tools


CATEGORY_EXAMPLES = (
    "create_atlas_project", "draw_geometry", "create_layered_sprite", "duplicate_layer",
    "set_frame_durations", "merge_sprites_as_frames", "apply_palette_preset", "get_pixels_rect",
    "compare_frames", "render_onion_skin", "inspect_pixel_quality", "crop_canvas", "copy_region",
    "apply_dither_pattern", "outline_native", "create_slice", "set_tiles", "draw_text",
    "export_spritesheet", "review_minecraft_block", "start_preview_server",
)


type Detail = Literal["brief", "call", "full"]


class ToolMatch(ContractModel):
    name: str
    category: str
    invocation: ToolInvocation
    description: str
    effect: Effect
    required_choices: list[tuple[str, ...]] = Field(default_factory=list, exclude_if=lambda groups: not groups)
    exclusive_constraints: list[tuple[str, ...]] = Field(default_factory=list, exclude_if=lambda groups: not groups)
    effect_note: str | None = Field(default=None, exclude_if=lambda note: note is None)
    distinction: str | None = Field(default=None, exclude_if=lambda text: text is None)


class BriefToolDefinition(ToolMatch):
    required: list[str]


class CallToolDefinition(ToolMatch):
    inputSchema: dict[str, Any]
    example: dict[str, Any]


class ToolDefinition(ToolMatch):
    inputSchema: dict[str, Any]
    outputSchema: dict[str, Any] | None = None
    examples: list[dict[str, Any]] = Field(default_factory=list)


class SearchResults(ContractModel):
    match_kind: MatchKind
    tools: list[BriefToolDefinition | CallToolDefinition | ToolDefinition]
    available_categories: list[str]
    next_offset: int | None


@dataclass(frozen=True, slots=True)
class ToolDiscovery:
    search_tool: ContractTool
    call_tool_contract: ContractTool
    _index: tuple[SearchEntry, ...]
    _tools: Mapping[str, ContractTool]

    @property
    def public_tools(self) -> tuple[ContractTool, ContractTool]:
        return (self.search_tool, self.call_tool_contract)

    def unknown_extension_message(self, name: str) -> str:
        _, candidates = rank_tools(list(self._index), name, "")
        suggestions = "; ".join(
            f"{spec.name} ({spec.invocation}): {self._tools[spec.name].description.splitlines()[0]}"
            for spec in candidates[:3]
        )
        return (
            f"Unknown extension tool '{name}'. Use search_tools(query=..., detail='call', limit=1) to inspect contracts. "
            f"Candidates: {suggestions}"
        )


def create_discovery(
    tools: Mapping[str, ContractTool],
    specs: Mapping[str, ToolSpec] = TOOL_CATALOG,
) -> ToolDiscovery:
    index = [
        SearchEntry.index(specs[name], tool.description, tool.parameters)
        for name, tool in tools.items()
    ]
    categories = list(dict.fromkeys(entry.spec.category for entry in index))

    def definition(spec: ToolSpec, detail: Detail) -> ToolMatch:
        tool = tools[spec.name]
        metadata = dict(
            name=spec.name, category=spec.category, invocation=spec.invocation, effect=spec.effect,
            effect_note=spec.effect_note, distinction=spec.distinction,
            required_choices=[rule.fields for rule in spec.exclusive_arguments if rule.required],
            exclusive_constraints=[rule.fields for rule in spec.exclusive_arguments if not rule.required],
        )
        summary = tool.description.partition("\n")[0]
        if detail == "brief":
            return BriefToolDefinition(**metadata, description=summary, required=tool.parameters.get("required", []))
        if detail == "call":
            return CallToolDefinition(
                **metadata, description=summary, inputSchema=tool.parameters, example=spec.examples[0],
            )
        return ToolDefinition(
            **metadata, description=tool.description, inputSchema=tool.parameters,
            outputSchema=tool.discovery_output_schema, examples=list(spec.examples),
        )

    async def search_tools(
        query: str = "",
        category: str = "",
        limit: Annotated[int, Field(ge=1, le=20)] = 5,
        offset: Annotated[int, Field(ge=0)] = 0,
        detail: Detail = "brief",
    ) -> ToolOutput[SearchResults]:
        """[Discovery] Find core and extension tools by name or intent.

        Args:
            query: Tool name or English/Chinese intent. Empty browses.
            category: Exact category, or empty for all.
            limit: Page size, 1 to 20.
            offset: Continue from next_offset.
            detail: brief for choices, call for one exact input contract and example, full for output schema and all examples.
        """
        if category and category not in categories:
            raise ToolError(f"Unknown category '{category}'. Available categories: {', '.join(categories)}")
        kind, matches = rank_tools(index, query, category)
        confident = kind in ("exact", "intent") and offset == 0
        view = detail
        summary = "Use invocation to choose direct or call_tool."
        if kind == "not_found":
            if category and matches and matches[0].name == query.casefold().strip():
                summary = f"Tool '{matches[0].name}' is registered in category '{matches[0].category}', not '{category}'."
            else:
                summary = (
                    f"No tool named '{query.strip()}' is registered. "
                    "Choose an exact registered tool name from the closest candidates below."
                )
        elif kind == "fallback":
            summary = "No confident match. Check distinction or refine the query."
        elif kind == "ambiguous":
            summary = "Compare distinction and effect, then choose an exact tool name."
        if detail == "call":
            if confident:
                matches = matches[:1]
            else:
                view = "brief"
                if kind == "not_found":
                    summary += " Request detail='call' with limit=1 using an exact registered tool name."
                else:
                    summary = "Choose an exact tool name from the candidates, then request detail='call' with limit=1."

        selected = matches[offset:offset + limit]
        next_offset = offset + len(selected)
        search = SearchResults(
            match_kind=kind, tools=[definition(spec, view) for spec in selected],
            available_categories=categories, next_offset=next_offset if next_offset < len(matches) else None,
        )
        steps = []
        if detail == "brief" and confident:
            steps.append(NextStep(
                tool="search_tools", step=0, when="fetch the input contract before calling",
                args={"query": selected[0].name, "detail": "call", "limit": 1},
            ))
        return ToolOutput(summary=summary, data=search, next=steps)

    async def call_tool(name: str, arguments: dict[str, Any]) -> ToolOutput[JsonValue]:
        """[Discovery] Execute an extension found via search_tools(query=name, detail="call", limit=1).

        Args:
            name: Tool with invocation='call_tool'. Invoke direct tools by name.
            arguments: Parameters matching the tool's inputSchema and cross-field constraints.
        """
        raise RuntimeError("call_tool must be executed through ToolDispatcher")

    examples = [f"{specs[name].category} ({name})" for name in CATEGORY_EXAMPLES if name in specs]
    summary, rest = search_tools.__doc__.split("\n", 1)
    if examples:
        categories_hint = "Extension categories: " + ", ".join(examples) + "."
        search_description = f"{summary}\n\n        {categories_hint}\n{rest}"
    else:
        search_description = f"{summary}\n{rest}"
    return ToolDiscovery(
        search_tool=ContractTool.from_function(search_tools, description=search_description),
        call_tool_contract=ContractTool.from_function(call_tool),
        _index=tuple(index),
        _tools=tools,
    )
