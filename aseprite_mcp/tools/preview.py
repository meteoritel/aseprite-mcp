import os
from typing import Annotated

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ..core.contracts import ToolOutput
from ..core.results import PreviewStatus
from ..core.session import Session
from ..core.state import get_workspace_dir, resolve_path

Port = Annotated[int, Field(ge=1, le=65535)]


async def start_preview_server(ctx: Context[Session], directory: str = "", port: Port = 8000) -> ToolOutput[PreviewStatus]:
    """Serve a directory on localhost until stopped or the session ends.

    Args:
        directory: Directory to serve. Defaults to the workspace.
        port: Local TCP port.
    """
    directory = resolve_path(directory) if directory else get_workspace_dir()
    if not os.path.isdir(directory):
        raise ToolError(f"Directory {directory} not found")
    ctx.request_context.lifespan_context.start_preview(port, directory)
    return ToolOutput(
        summary="Preview server started",
        data=PreviewStatus(port=port, running=True, url=f"http://127.0.0.1:{port}/"),
    )


async def stop_preview_server(ctx: Context[Session], port: Port = 8000) -> ToolOutput[PreviewStatus]:
    """Stop this session's local HTTP preview.

    Args:
        port: Port returned by start_preview_server.
    """
    ctx.request_context.lifespan_context.stop_preview(port)
    return ToolOutput(summary="Preview server stopped", data=PreviewStatus(port=port, running=False))
