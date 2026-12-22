"""Discover the complete tool catalog and execute extension tools."""

from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field, JsonValue

from .core.contracts import ContractModel, ContractTool, NextStep, ToolOutput
from .tool_catalog import TOOL_CATALOG, Effect, ToolSpec
from .tool_search import MatchKind, SearchEntry, rank_tools


type Detail = Literal["brief", "call", "full"]


class ToolMatch(ContractModel):
    name: str
    category: str
    invocation: Literal["direct", "call_tool"]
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


def create_discovery_tools(tools: dict[str, ContractTool]) -> list[ContractTool]:
    index = [
        SearchEntry.index(TOOL_CATALOG[name], tool.description, tool.parameters)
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
        summary = "Check match_kind and distinction before picking a tool. Call direct tools by name and extensions via call_tool(name=..., arguments=...)."
        if kind == "fallback":
            summary = "No confident match (match_kind='fallback'). Check distinction, output format, and layer preservation before calling."
        elif kind == "ambiguous":
            summary = "Multiple candidates match (match_kind='ambiguous'). Compare distinction, output format, and layer preservation before picking."
        if detail == "call":
            if confident:
                matches = matches[:1]
            else:
                view = "brief"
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

    async def call_tool(name: str, arguments: dict[str, Any], ctx: Context) -> ToolOutput[JsonValue]:
        """[Discovery] Execute an extension found via search_tools(query=name, detail="call", limit=1).

        Args:
            name: Tool with invocation='call_tool'. Invoke direct tools by name.
            arguments: Parameters matching the tool's inputSchema and cross-field constraints.
        """
        if name not in tools or TOOL_CATALOG[name].tier != "extension":
            if name in tools:
                raise ToolError(f"'{name}' is a core tool; call {name} directly with its arguments.")
            _, candidates = rank_tools(index, name, "")
            suggestions = "; ".join(
                f"{spec.name} ({spec.invocation}): {tools[spec.name].description.splitlines()[0]}"
                for spec in candidates[:3]
            )
            raise ToolError(
                f"Unknown extension tool '{name}'. Use search_tools(query=..., detail='call', limit=1) to inspect contracts. "
                f"Candidates: {suggestions}"
            )
        return await tools[name].run(arguments, ctx, convert_result=True)

    category_examples = {}
    for spec in TOOL_CATALOG.values():
        if spec.tier == "extension":
            category_examples.setdefault(spec.category, spec.name)
    categories_hint = "Extension categories: " + ", ".join(
        f"{category} ({tool_name})" for category, tool_name in category_examples.items()
    ) + "."
    summary, rest = search_tools.__doc__.split("\n", 1)
    search_description = f"{summary}\n\n        {categories_hint}\n{rest}"
    return [
        ContractTool.from_function(search_tools, description=search_description),
        ContractTool.from_function(call_tool),
    ]
