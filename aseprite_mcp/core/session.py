"""Resources owned by one MCP server lifespan."""

from dataclasses import dataclass, field
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from mcp.server.mcpserver.exceptions import ToolError

from .review_snapshots import ReviewSnapshots


@dataclass
class Session:
    snapshots: ReviewSnapshots = field(default_factory=ReviewSnapshots)
    previews: dict[int, ThreadingHTTPServer] = field(default_factory=dict)

    def start_preview(self, port: int, directory: str) -> None:
        if port in self.previews:
            raise ToolError(f"Preview already running on port {port}. Stop it first.")
        handler = partial(SimpleHTTPRequestHandler, directory=directory)
        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), handler)
        except OSError as exc:
            raise ToolError(f"Cannot start preview on port {port}. {exc}") from exc
        Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        self.previews[port] = server

    def stop_preview(self, port: int) -> None:
        server = self.previews.pop(port, None)
        if server is None:
            raise ToolError(f"This session has no preview on port {port}")
        with server:
            server.shutdown()

    def close(self) -> None:
        for port in list(self.previews):
            self.stop_preview(port)
