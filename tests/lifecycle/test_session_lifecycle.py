"""Lean OS transport, pre-commit cancellation, and cross/same-project stdio concurrency boundaries."""

import asyncio
import json
import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import threading
import time

import pytest

from aseprite_mcp.core import editing
from aseprite_mcp.core.commands import AsepriteCommand
from support import REPO_ROOT, call, connected_server, digest, frame_image, paint, run, verify_aseprite_binary

pytestmark = pytest.mark.lifecycle

CLIENT_CODE = """
import json, os, subprocess, sys, time, queue, threading
env = dict(os.environ)
env["PYTHONPATH"] = r"{repo}"
server = subprocess.Popen(
    [sys.executable, "-B", "-m", "aseprite_mcp"],
    cwd=r"{repo}", env=env,
    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    text=True, encoding="utf-8", errors="replace",
)
request = {{
    "jsonrpc": "2.0", "id": 1, "method": "initialize",
    "params": {{"protocolVersion": "2024-11-05", "capabilities": {{}},
                "clientInfo": {{"name": "stdio-lifecycle-test", "version": "1"}}}},
}}
server.stdin.write(json.dumps(request) + "\\n")
server.stdin.flush()
lines = queue.Queue()
threading.Thread(target=lambda: lines.put(server.stdout.readline()), daemon=True).start()
try:
    reply = lines.get(timeout=10)
except queue.Empty:
    server.kill(); server.wait(timeout=5)
    raise SystemExit("HANDSHAKE_TIMEOUT")
if not reply or '"result"' not in reply:
    print("HANDSHAKE_FAILED", flush=True)
    sys.exit(1)
print("READY " + str(server.pid), flush=True)
time.sleep(600)
""".format(repo=REPO_ROOT)


def _pid_alive(pid: int) -> bool:
    if os.name == "nt":
        result = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return str(pid) in (result.stdout or "")
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _kill_tree(pid: int) -> None:
    if not _pid_alive(pid):
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    else:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def test_stdio_server_exits_when_client_process_dies():
    env = dict(os.environ, PYTHONPATH=REPO_ROOT)
    client = subprocess.Popen(
        [sys.executable, "-B", "-c", CLIENT_CODE],
        env=env,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    server_pid = None
    try:
        lines: queue.Queue[str] = queue.Queue()
        threading.Thread(target=lambda: lines.put(client.stdout.readline()), daemon=True).start()
        line = (lines.get(timeout=15) or "").strip()
        client.stdout.close()
        assert line.startswith("READY "), f"server did not complete initialize handshake: {line!r}"
        server_pid = int(line.split()[1])
        assert _pid_alive(server_pid), "server was not running before disconnect"

        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(client.pid), "/F"],
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        else:
            os.kill(client.pid, signal.SIGKILL)

        deadline = time.monotonic() + 6
        while time.monotonic() < deadline and _pid_alive(server_pid):
            time.sleep(0.1)
        assert not _pid_alive(server_pid), "server remained alive after client disconnect"
    finally:
        _kill_tree(client.pid)
        if server_pid is not None:
            _kill_tree(server_pid)


def test_cancel_before_commit_cleans_staging_and_script(tmp_path, monkeypatch):
    verify_aseprite_binary()
    from aseprite_mcp.tools import canvas

    filename = str(tmp_path / "cancel_guard.aseprite")
    run(canvas.create_canvas(16, 16, filename=filename))
    paint(filename)
    original = digest(filename)
    marker = tmp_path / "saved"
    script_paths = []
    execute = AsepriteCommand.run_command

    async def track_script(args):
        request_arg = next(arg for arg in args if arg.startswith("request="))
        request = Path(request_arg.removeprefix("request="))
        script_paths.extend([request, Path(json.loads(request.read_bytes())["arguments"]["script"])])
        return await execute(args)

    monkeypatch.setattr(AsepriteCommand, "run_command", track_script)

    async def scenario():
        task = asyncio.create_task(editing.execute_managed_script(f'''
            local spr = app.activeSprite
            spr.layers[2]:cel(spr.frames[1]).image:clear()
            spr:saveAs(spr.filename)
            local f = io.open("{marker.as_posix()}", "w"); f:write("saved"); f:close()
            while true do end
        ''', filename))
        async with asyncio.timeout(5):
            while not marker.exists():
                await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    run(scenario())
    assert digest(filename) == original
    assert script_paths and all(not path.exists() for path in script_paths)
    assert not list(Path(filename).parent.glob(".aseprite-edit-*"))


def test_cross_file_concurrency_and_same_file_cancel_over_stdio(tmp_path):
    verify_aseprite_binary()
    first, second = tmp_path / "a.aseprite", tmp_path / "b.aseprite"
    marker_a, marker_b = tmp_path / "a.started", tmp_path / "b.started"
    hold_marker, queued_marker = tmp_path / "hold.started", tmp_path / "queued.started"

    with connected_server() as (send, receive):
        assert not call(send, receive, "create_canvas", {"width": 4, "height": 4, "filename": str(first)}, 1)["isError"]
        assert not call(send, receive, "create_canvas", {"width": 4, "height": 4, "filename": str(second)}, 2)["isError"]

        def barrier_script(own_marker: Path, peer_marker: Path, r: int, g: int, b: int) -> str:
            return f'''
            local spr = app.activeSprite
            local f = io.open("{own_marker.as_posix()}", "w"); f:write("1"); f:close()
            local deadline = os.clock() + 8.0
            local seen = false
            while os.clock() < deadline do
                local p = io.open("{peer_marker.as_posix()}", "r")
                if p then p:close(); seen = true; break end
            end
            if not seen then error("Peer process did not run concurrently") end
            local cel = spr.layers[1]:cel(spr.frames[1])
            if not cel then cel = spr:newCel(spr.layers[1], spr.frames[1], Image(spr.width, spr.height, spr.colorMode), Point(0, 0)) end
            cel.image:putPixel(0, 0, app.pixelColor.rgba({r}, {g}, {b}, 255))
            spr:saveAs(spr.filename)
            print("OVERLAPPED")
            '''

        send("tools/call", {"name": "run_lua_script", "arguments": {
            "filename": str(first), "script": barrier_script(marker_a, marker_b, 255, 0, 0),
        }}, 10)
        send("tools/call", {"name": "run_lua_script", "arguments": {
            "filename": str(second), "script": barrier_script(marker_b, marker_a, 0, 0, 255),
        }}, 11)
        res_a, res_b = receive(10), receive(11)
        assert not res_a["isError"] and "OVERLAPPED" in res_a["structuredContent"]["data"]["stdout"]
        assert not res_b["isError"] and "OVERLAPPED" in res_b["structuredContent"]["data"]["stdout"]

        # Same-file active + queued cancellation leaves surviving queued edit intact and cleans staging.
        send("tools/call", {"name": "run_lua_script", "arguments": {
            "filename": str(first),
            "auto_save": True,
            "script": (
                'local s = app.activeSprite; s.layers[1]:cel(s.frames[1]).image:putPixel(1, 0, app.pixelColor.rgba(255, 255, 0, 255)); '
                f'local f = io.open("{hold_marker.as_posix()}", "w"); f:write("1"); f:close(); '
                'while true do end'
            ),
        }}, 20)
        deadline = time.monotonic() + 5
        while not hold_marker.exists():
            assert time.monotonic() < deadline, "Active same-file edit did not start"
            time.sleep(0.01)

        send("tools/call", {"name": "run_lua_script", "arguments": {
            "filename": str(first),
            "script": f'local f = io.open("{queued_marker.as_posix()}", "w"); f:write("1"); f:close()',
        }}, 21)
        send("tools/call", {"name": "draw_sprite_maps", "arguments": {
            "filename": str(first),
            "maps": [{"layer_name": "Layer 1", "frame_index": 1, "x": 2, "y": 0, "rows": ["G"], "palette": {"G": "#00ff00"}}],
        }}, 22)
        send("notifications/cancelled", {"requestId": 21, "reason": "cancel queued call"})
        send("notifications/cancelled", {"requestId": 20, "reason": "cancel active call"})
        assert receive(22)["isError"] is False
        assert not queued_marker.exists()

    img_a = frame_image(str(first), 1, tmp_path)
    assert img_a.getpixel((0, 0)) == (255, 0, 0, 255)
    assert img_a.getpixel((1, 0))[3] == 0  # Cancelled auto_save edit did not commit.
    assert img_a.getpixel((2, 0)) == (0, 255, 0, 255)
    assert frame_image(str(second), 1, tmp_path).getpixel((0, 0)) == (0, 0, 255, 255)
    assert not list(tmp_path.glob(".aseprite-edit-*"))
