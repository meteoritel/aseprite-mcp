"""Isolated MCP stdio session contracts: handshake, one-time skill notice, snapshot isolation, and startup fail-fast."""

import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import threading

from PIL import Image
import pytest

from support import REPO_ROOT, RESPONSE_TIMEOUT_SECONDS, call, connected_server

pytestmark = pytest.mark.contract

PROTOCOL_VERSION_META_KEY = "io.modelcontextprotocol/protocolVersion"
CLIENT_INFO_META_KEY = "io.modelcontextprotocol/clientInfo"
CLIENT_CAPABILITIES_META_KEY = "io.modelcontextprotocol/clientCapabilities"


def _read_response(server: subprocess.Popen[str]) -> dict:
    lines: queue.Queue[str] = queue.Queue()
    threading.Thread(target=lambda: lines.put(server.stdout.readline()), daemon=True).start()
    line = lines.get(timeout=RESPONSE_TIMEOUT_SECONDS)
    assert line, "stdio server closed before replying"
    return json.loads(line)


def test_server_discover_then_tools_list_over_stdio():
    client_meta = {
        PROTOCOL_VERSION_META_KEY: "2026-07-28",
        CLIENT_INFO_META_KEY: {"name": "protocol-test", "version": "1"},
        CLIENT_CAPABILITIES_META_KEY: {},
    }
    env = dict(os.environ, PYTHONPATH=REPO_ROOT, ASEPRITE_PATH="missing-aseprite-discover")
    server = subprocess.Popen(
        [sys.executable, "-B", "-m", "aseprite_mcp"],
        cwd=REPO_ROOT,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
    )
    try:
        server.stdin.write(json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "server/discover",
            "params": {"_meta": client_meta},
        }) + "\n")
        server.stdin.flush()
        discover_response = _read_response(server)
        assert discover_response["id"] == 1

        server.stdin.write(json.dumps({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/list",
            "params": {"_meta": client_meta},
        }) + "\n")
        server.stdin.flush()
        tools_response = _read_response(server)
        assert tools_response["id"] == 2

        discover = discover_response["result"]
        assert "2026-07-28" in discover["supportedVersions"]
        assert discover["resultType"] == "complete"
        assert "tools" in discover["capabilities"]
        assert "create_canvas" in {tool["name"] for tool in tools_response["result"]["tools"]}

        server.stdin.close()
        assert server.wait(timeout=RESPONSE_TIMEOUT_SECONDS) == 0
    finally:
        if server.poll() is None:
            server.kill()
            server.wait()


@pytest.mark.parametrize("first", ["review_frame", "search_tools"])
def test_first_success_notifies_once_per_session(tmp_path, first):
    reference = tmp_path / "reference.png"
    Image.new("RGBA", (2, 2)).save(reference)
    arguments = {
        "generate_color_ramp": {"base_color": "#345678"},
        "search_tools": {"query": "review_frame"},
        "call_tool": {"name": "list_palette_presets", "arguments": {}},
        "review_frame": {"filename": str(reference), "frame_index": 1},
    }
    with connected_server(env={"ASEPRITE_PATH": "missing-aseprite"}) as (send, receive):
        assert call(send, receive, "search_tools", {"limit": 0})["isError"]
        assert call(send, receive, "get_sprite_info", {})["isError"]
        reply = call(send, receive, first, arguments[first])
        assert not reply["isError"], reply
        assert json.loads(reply["content"][0]["text"]) == reply["structuredContent"]
        if first == "review_frame":
            assert reply["content"][1]["type"] == "image"
        notice = reply["structuredContent"]["notice"]
        assert "Use aseprite-mcp-use first" in notice
        assert "https://github.com/meteoritel/aseprite-mcp/tree/main/skills/aseprite-mcp-use" in notice
        assert "continue without it or install it" in notice and "Never decide for the user" in notice
        for name in ("search_tools", "call_tool", "generate_color_ramp"):
            later = call(send, receive, name, arguments[name])
            assert "notice" not in later["structuredContent"]
            assert json.loads(later["content"][0]["text"]) == later["structuredContent"]


def test_session_snapshot_isolation_and_preview_cleanup_without_aseprite(tmp_path):
    raster = tmp_path / "external.png"
    img = Image.new("RGBA", (2, 2), (10, 20, 30, 255))
    img.save(raster)

    with connected_server(env={"ASEPRITE_PATH": "missing-aseprite-snapshots"}) as (send, receive):
        first = call(send, receive, "review_frame", {"filename": str(raster), "frame_index": 1, "grid_mode": "none"})
        assert not first["isError"], first
        snap_id = first["structuredContent"]["data"]["snapshot_id"]
        preview_file = Path(first["structuredContent"]["data"]["preview_png"])
        assert snap_id and preview_file.is_file()

        img.putpixel((1, 0), (200, 100, 50, 255))
        img.save(raster)
        diff = call(send, receive, "review_frame", {
            "filename": str(raster), "frame_index": 1, "grid_mode": "none", "before_id": snap_id,
        })
        assert not diff["isError"], diff
        assert diff["structuredContent"]["data"]["changes"]["composite"] == {
            "changed_pixels": 1,
            "changed_bounds": {"x": 1, "y": 0, "width": 1, "height": 1},
        }
    assert not preview_file.exists()

    with connected_server(env={"ASEPRITE_PATH": "missing-aseprite-snapshots-2"}) as (send, receive):
        expired = call(send, receive, "review_frame", {
            "filename": str(raster), "frame_index": 1, "grid_mode": "none", "before_id": snap_id,
        })
        assert expired["isError"] and "Review the same target again" in expired["content"][0]["text"]


@pytest.fixture(scope="module")
def copied_package_root(tmp_path_factory):
    staging = tmp_path_factory.mktemp("startup-check")
    shutil.copytree(Path(REPO_ROOT) / "aseprite_mcp", staging / "aseprite_mcp", ignore=shutil.ignore_patterns("__pycache__"))
    return staging


@pytest.mark.parametrize("resource", ["missing", "blank", "unreadable", "invalid-utf8"])
def test_startup_requires_readable_nonempty_instructions(copied_package_root, resource):
    instructions = copied_package_root / "aseprite_mcp" / "instructions.md"
    if instructions.is_dir():
        instructions.rmdir()
    elif instructions.exists():
        instructions.unlink()
    if resource == "blank":
        instructions.write_text(" \n\t", encoding="utf-8")
    elif resource == "unreadable":
        instructions.mkdir()
    elif resource == "invalid-utf8":
        instructions.write_bytes(b"\xff")
    result = subprocess.run(
        [sys.executable, "-B", "-m", "aseprite_mcp"],
        cwd=copied_package_root,
        input="",
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
    )
    assert result.returncode != 0
    assert not result.stdout
    assert str(instructions) in result.stderr
    assert "Restore a readable, nonempty UTF-8 instructions.md" in result.stderr
