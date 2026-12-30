"""Aseprite MCP - Model Context Protocol implementation for Aseprite."""

from contextlib import asynccontextmanager
from pathlib import Path

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.types import Tool as MCPTool

from .core.contracts import LISTED_OUTPUT_SCHEMA
from .core.instructions import load_instructions
from .tool_dispatch import ToolDispatcher

__version__ = "0.1.0"
__author__ = "Divyansh Singh"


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


class AsepriteServer(MCPServer):
    def __init__(self, *args, dispatcher: ToolDispatcher, **kwargs):
        super().__init__(*args, tools=dispatcher.public_tools, **kwargs)
        self._dispatcher = dispatcher

    async def call_tool(self, name, arguments, context=None):
        if context is None:
            context = Context(mcp_server=self, subscriptions=self._subscriptions)
        return await self._dispatcher.call(name, arguments, context)

    async def list_tools(self) -> list[MCPTool]:
        tools = await super().list_tools()
        return [tool.model_copy(update={"output_schema": LISTED_OUTPUT_SCHEMA}) for tool in tools]


def create_server() -> AsepriteServer:
    """Assemble the public tools and the discovery interface."""
    instructions = load_instructions(Path(__file__).resolve().parent / "instructions.md")
    dispatcher = ToolDispatcher.from_catalog()
    return AsepriteServer(
        "aseprite", version=__version__, instructions=instructions, dispatcher=dispatcher, lifespan=_lifespan,
    )
