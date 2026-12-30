"""Exercise an installed wheel from an external virtual environment with python -I."""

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


async def check_session(server: StdioServerParameters, instructions: str, version: str) -> None:
    async with stdio_client(server) as streams, ClientSession(*streams, read_timeout_seconds=30) as session:
        handshake = await session.initialize()
        assert handshake.server_info.version == version, handshake.server_info
        assert handshake.instructions == instructions, "MCP instructions differ from the installed wheel"

        project = "wheel.aseprite"
        created = await session.call_tool("create_canvas", {
            "filename": project, "width": 1, "height": 1, "initial_layers": ["ink"],
        })
        assert not created.is_error, created.content

        palette = {"A": "#3267AB"}
        painted = await session.call_tool("draw_sprite_maps", {
            "filename": project, "frame_index": 1, "palette": palette,
            "maps": [{"layer_name": "ink", "rows": ["A"]}],
        })
        assert not painted.is_error, painted.content

        sampled = await session.call_tool("get_sprite_map", {
            "filename": project, "frame_index": 1, "layer_name": "ink", "palette": palette,
            "region": {"x": 0, "y": 0, "width": 1, "height": 1},
        })
        assert not sampled.is_error, sampled.content
        assert sampled.structured_content["data"]["rows"] == ["A"], sampled.content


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
    releases = load_version_map()
    assert releases.default_version in releases.versions, releases.default_version

    cli = Path(sysconfig.get_path("scripts")) / ("aseprite-mcp.exe" if os.name == "nt" else "aseprite-mcp")
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    with TemporaryDirectory(dir=Path.cwd()) as workspace:
        env["ASEPRITE_MCP_WORKSPACE"] = workspace
        reported = subprocess.check_output([cli, "--version"], env=env, text=True, timeout=15).strip()
        assert reported == f"aseprite-mcp {dist.version}", reported
        subprocess.run([cli, "check"], env=env, check=True, timeout=45)
        server = StdioServerParameters(command=str(cli), env=env)
        asyncio.run(check_session(server, instructions, dist.version))
    print(f"{reported}: wheel assets, MCP handshake and native pixel round trip OK ({package})")


if __name__ == "__main__":
    main()
