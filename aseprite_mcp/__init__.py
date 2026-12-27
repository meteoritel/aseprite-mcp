"""Aseprite MCP - Model Context Protocol implementation for Aseprite."""

from contextlib import asynccontextmanager
from functools import wraps
from importlib import import_module
from pathlib import Path

from mcp.server import MCPServer
from mcp.shared.exceptions import MCPError
from mcp.types import INVALID_PARAMS, CallToolResult, TextContent, Tool as MCPTool

from .core.concurrency import ExpandedPlan, ResourceLockManager, scheduled_resources
from .core.contracts import LISTED_OUTPUT_SCHEMA, ContractTool, ContractValidationError, image_tool_result
from .core.instructions import load_instructions
from .core.state import bind_active_file
from .core.workflow import build_next_steps
from .tool_catalog import TOOL_CATALOG, ToolSpec
from .tool_discovery import create_discovery_tools


@asynccontextmanager
async def _lifespan(server):
    from .core.session import Session
    from .core.state import cleanup_review_directory

    session = Session()
    try:
        yield session
    finally:
        session.close()
        cleanup_review_directory()


def _load_tool(spec: ToolSpec, lock_manager: ResourceLockManager) -> ContractTool:
    module = import_module(f".tools.{spec.module}", __name__)
    fn = getattr(module, spec.name)
    tool = ContractTool.from_function(
        fn, description=f"[{spec.stage.label}] {fn.__doc__}",
        exclusive_arguments=spec.exclusive_arguments,
        unknown_argument_hints=dict(spec.unknown_argument_hints),
    )
    if not spec.examples or not spec.terms:
        raise ValueError(f"Tool {spec.name} requires examples and search terms")
    for example in spec.examples:
        tool.validate_example(example)

    @wraps(fn)
    async def scheduled(**arguments):
        with bind_active_file():
            plan = spec.resources(arguments)
            while True:
                try:
                    async with scheduled_resources(lock_manager, plan):
                        output = await fn(**arguments)
                        output.next = build_next_steps(spec.name, arguments=arguments, data=output.data)
                        return image_tool_result(output) if output.pngs else output
                except ExpandedPlan as expanded:
                    plan = expanded.plan

    tool.fn = scheduled
    return tool


class AsepriteServer(MCPServer):
    async def call_tool(self, name, arguments, context=None):
        if self._tool_manager.get_tool(name) is None:
            spec = TOOL_CATALOG.get(name)
            if spec is not None and spec.tier == "extension":
                raise MCPError(INVALID_PARAMS, f"'{name}' is an extension tool. Use call_tool(name='{name}', arguments=...).")
            raise MCPError(INVALID_PARAMS, f"Unknown tool '{name}'")

        try:
            return await super().call_tool(name, arguments, context)
        except ContractValidationError as exc:
            return CallToolResult(
                content=[TextContent(type="text", text=str(exc))],
                structured_content=exc.payload.model_dump(mode="json", exclude_none=True),
                is_error=True,
            )

    async def list_tools(self) -> list[MCPTool]:
        tools = await super().list_tools()
        return [tool.model_copy(update={"output_schema": LISTED_OUTPUT_SCHEMA}) for tool in tools]


def create_server() -> MCPServer:
    """Assemble the public tools and the discovery interface."""
    instructions = load_instructions(Path(__file__).resolve().parent / "instructions.md")
    lock_manager = ResourceLockManager()
    catalog = {spec.name: _load_tool(spec, lock_manager) for spec in TOOL_CATALOG.values()}
    discovery = create_discovery_tools(catalog)
    if any(tool.name in catalog for tool in discovery):
        raise ValueError("Discovery tool name already exists in the tool catalog")

    core = [catalog[spec.name] for spec in TOOL_CATALOG.values() if spec.tier == "core"]
    return AsepriteServer("aseprite", instructions=instructions, tools=core + discovery, lifespan=_lifespan)


__version__ = "0.1.0"
__author__ = "Divyansh Singh"
