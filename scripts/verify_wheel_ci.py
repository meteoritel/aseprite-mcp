"""Verify an installed wheel in an isolated external virtual environment without requiring Aseprite."""

from __future__ import annotations

import asyncio
from importlib.metadata import distribution
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory

from mcp.client import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

import aseprite_mcp
from aseprite_mcp.core.minecraft.version import load_version_map

_REQUIRED_PUBLIC_TOOLS = {
    "search_tools",
    "call_tool",
    "create_canvas",
    "draw_sprite_maps",
    "review_frame",
}


async def verify_stdio_contract(server: StdioServerParameters, instructions: str, version: str) -> None:
    async with stdio_client(server) as streams, ClientSession(*streams, read_timeout_seconds=30) as session:
        handshake = await session.initialize()
        assert handshake.server_info.version == version, handshake.server_info
        assert handshake.instructions == instructions, "MCP instructions differ from the installed wheel"

        listed = await session.list_tools()
        names = {tool.name for tool in listed.tools}
        missing = _REQUIRED_PUBLIC_TOOLS - names
        assert not missing, f"Missing expected public MCP tools: {sorted(missing)}"


def main() -> None:
    if not sys.flags.isolated or not __debug__:
        raise SystemExit("Use python -I without -O to isolate imports and enable assertions.")
    checkout = Path(__file__).resolve().parents[1]
    if Path.cwd().is_relative_to(checkout) or Path(sys.prefix).resolve().is_relative_to(checkout):
        raise SystemExit("Run from outside the checkout using a clean external virtual environment.")

    dist = distribution("aseprite-mcp")
    package = Path(dist.locate_file("aseprite_mcp")).resolve()
    if Path(aseprite_mcp.__file__).resolve().parent != package:
        raise SystemExit("Imported aseprite_mcp is not the installed wheel.")
    assert aseprite_mcp.__version__ == dist.version, (aseprite_mcp.__version__, dist.version)

    instructions = (package / "instructions.md").read_text(encoding="utf-8").strip()
    assert instructions, "instructions.md is empty"
    for rel in ("lua_runtime/run.lua", "lua_runtime/preflight.lua"):
        assert (package / rel).is_file(), f"Missing packaged Lua file: {rel}"
    releases = load_version_map()
    assert releases.default_version in releases.versions, releases.default_version

    cli = Path(sysconfig.get_path("scripts")) / ("aseprite-mcp.exe" if os.name == "nt" else "aseprite-mcp")
    assert cli.is_file(), f"Installed CLI entry point not found: {cli}"

    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    with TemporaryDirectory(dir=Path.cwd()) as workspace:
        env["ASEPRITE_MCP_WORKSPACE"] = workspace
        reported = subprocess.check_output([str(cli), "--version"], env=env, text=True, timeout=15).strip()
        assert reported == f"aseprite-mcp {dist.version}", reported
        server = StdioServerParameters(command=str(cli), env=env)
        asyncio.run(verify_stdio_contract(server, instructions, dist.version))

    print(f"{reported}: wheel assets and stdio MCP contract OK ({package})")


if __name__ == "__main__":
    main()
