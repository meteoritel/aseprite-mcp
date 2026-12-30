"""Isolated MCP stdio session contracts: handshake, snapshot isolation, and startup fail-fast."""

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys

from PIL import Image
import pytest

from aseprite_mcp import __version__
from support import REPO_ROOT, call, connected_server

pytestmark = pytest.mark.contract


@pytest.mark.parametrize("protocol_version", ["2025-11-25", "2026-07-28"])
def test_stdio_protocol_and_tool_errors(protocol_version):
    with connected_server(protocol_version=protocol_version, env={"ASEPRITE_PATH": "missing-aseprite"}) as (send, receive):
        send("tools/list", {}, 1)
        names = {tool["name"] for tool in receive(1)["tools"]}
        assert {"create_canvas", "call_tool"} <= names
        assert "measure_text" not in names

        for name, hint in (("missing_tool", "Unknown tool"), ("measure_text", "call_tool")):
            error = call(send, receive, name, {}, expect_error=True)
            assert error["code"] == -32602
            assert name in error["message"] and hint in error["message"]

        for tool, arguments, hint in [
            ("call_tool", {"name": "missing_tool", "arguments": {}}, "Candidates:"),
            ("call_tool", {"name": "create_canvas", "arguments": {}}, "call create_canvas directly"),
            ("search_tools", {"limit": "1"}, "limit"),
            ("search_tools", {"category": "unknown"}, "Unknown category"),
        ]:
            reply = call(send, receive, tool, arguments)
            assert reply["isError"] and hint in reply["content"][0]["text"], reply

        first = call(send, receive, "generate_color_ramp", {"base_color": "#abc"})
        _assert_success_without_notice(first, "generate_color_ramp")
        _assert_success_without_notice(call(send, receive, "search_tools", {"query": "create_canvas"}), "search_tools")


def _assert_success_without_notice(reply, label):
    assert not reply["isError"], (label, reply)
    payload = reply["structuredContent"]
    assert "notice" not in payload, label
    assert json.loads(reply["content"][0]["text"]) == payload, label


def test_review_session_tracks_snapshots_and_cleans_up_on_exit(tmp_path):
    raster = tmp_path / "external.png"
    img = Image.new("RGBA", (2, 2), (10, 20, 30, 255))
    img.save(raster)

    with connected_server(env={"ASEPRITE_PATH": "missing-aseprite"}) as (send, receive):
        assert call(send, receive, "search_tools", {"limit": 0})["isError"]
        assert call(send, receive, "get_sprite_info", {})["isError"]
        first = call(send, receive, "review_frame", {
            "filename": str(raster), "frame_index": 1, "grid_mode": "none",
        })
        assert not first["isError"], first
        assert json.loads(first["content"][0]["text"]) == first["structuredContent"]
        assert first["content"][1]["type"] == "image"
        assert "notice" not in first["structuredContent"]

        for name, arguments in [
            ("search_tools", {"query": "review_frame"}),
            ("call_tool", {"name": "list_palette_presets", "arguments": {}}),
            ("generate_color_ramp", {"base_color": "#345678"}),
        ]:
            _assert_success_without_notice(call(send, receive, name, arguments), name)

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

    with connected_server(env={"ASEPRITE_PATH": "missing-aseprite-2"}) as (send, receive):
        expired = call(send, receive, "review_frame", {
            "filename": str(raster), "frame_index": 1, "grid_mode": "none", "before_id": snap_id,
        })
        assert expired["isError"] and "Review the same target again" in expired["content"][0]["text"]


def test_preview_server_is_owned_by_the_session(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        address = sock.getsockname()
    with connected_server() as (send, receive):
        preview = call(send, receive, "call_tool", {
            "name": "start_preview_server", "arguments": {"directory": str(tmp_path), "port": address[1]},
        })
        assert not preview["isError"], preview
        with socket.create_connection(address, timeout=2):
            pass
    with socket.socket() as sock:
        sock.bind(address)


@pytest.fixture(scope="module")
def copied_package_root(tmp_path_factory):
    staging = tmp_path_factory.mktemp("startup-check")
    shutil.copytree(Path(REPO_ROOT) / "aseprite_mcp", staging / "aseprite_mcp", ignore=shutil.ignore_patterns("__pycache__"))
    return staging


def test_source_cli_ignores_other_installation_metadata(copied_package_root, tmp_path):
    metadata = tmp_path / "aseprite_mcp-99.0.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text("Name: aseprite-mcp\nVersion: 99.0\n", encoding="utf-8")

    result = subprocess.run(
        [sys.executable, "-B", "-m", "aseprite_mcp", "--version"],
        cwd=copied_package_root, env=dict(os.environ, PYTHONPATH=str(tmp_path)),
        capture_output=True, text=True, encoding="utf-8", timeout=10, check=True,
    )
    assert result.stdout.strip() == f"aseprite-mcp {__version__}"


def test_startup_reports_a_missing_instructions_file(copied_package_root):
    instructions = copied_package_root / "aseprite_mcp" / "instructions.md"
    instructions.unlink()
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


def test_installed_server_starts_from_external_cwd_and_preserves_workspace(tmp_path):
    raster = tmp_path / "relative_target.png"
    Image.new("RGBA", (2, 2), (20, 40, 60, 255)).save(raster)

    # Launch without PYTHONPATH or ASEPRITE_MCP_WORKSPACE from an unrelated directory.
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in ("PYTHONPATH", "ASEPRITE_MCP_WORKSPACE", "ASERITE_MCP_WORKSPACE")
    }
    env["ASEPRITE_PATH"] = "missing-aseprite"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    requests = [
        {
            "jsonrpc": "2.0",
            "id": 0,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "cwd-test", "version": "1"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "review_frame",
                "arguments": {"filename": "relative_target.png", "frame_index": 1, "grid_mode": "none"},
            },
        },
    ]
    result = subprocess.run(
        [sys.executable, "-B", "-m", "aseprite_mcp"],
        cwd=tmp_path,
        env=env,
        input="\n".join(json.dumps(item) for item in requests) + "\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    replies = {msg["id"]: msg for msg in (json.loads(line) for line in result.stdout.splitlines() if line.strip()) if "id" in msg}
    assert replies[0]["result"]["serverInfo"]["version"] == __version__
    review = replies[1]["result"]
    assert not review["isError"], review
    assert Path(review["structuredContent"]["data"]["filename"]).resolve() == raster.resolve()
