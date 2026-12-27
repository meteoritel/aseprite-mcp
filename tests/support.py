"""Shared test helpers and independent artifact verification oracles."""

import asyncio
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import queue
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib

import pytest
from PIL import Image
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult
from pydantic import TypeAdapter

from aseprite_mcp.core.commands import resolve_aseprite_executable
from aseprite_mcp.core.contracts import BatchSpriteMapEdit, LayerGroupSpec, SpriteLayerRule

map_edits = TypeAdapter(list[BatchSpriteMapEdit]).validate_python
layer_groups = TypeAdapter(list[LayerGroupSpec]).validate_python
sprite_rules = TypeAdapter(list[SpriteLayerRule]).validate_python

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
RESPONSE_TIMEOUT_SECONDS = 10
FIXTURE_GLYPHS = {
    "A": [".##.", "#..#", "####", "#..#", "#..#", "...."],
    "B": ["###.", "#..#", "###.", "#..#", "###.", "...."],
    "O": [".##.", "#..#", "#..#", "#..#", ".##.", "...."],
}


def run(coro):
    return asyncio.run(coro)


def failure(coro):
    with pytest.raises(ToolError) as error:
        run(coro)
    return str(error.value)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).digest()


def _aseprite_executable(configured: str | None = None) -> str:
    location = resolve_aseprite_executable(configured)
    if location.executable is None:
        return configured if configured is not None else os.getenv("ASEPRITE_PATH", "aseprite")
    return location.executable


def verify_aseprite_binary(configured: str | None = None) -> str:
    """Resolve and verify a runnable Aseprite binary, failing pytest explicitly if unavailable."""
    try:
        location = resolve_aseprite_executable(configured)
    except ToolError as exc:
        pytest.fail(
            f"Native Aseprite tests require a working Aseprite binary: {exc}",
            pytrace=False,
        )

    resolved = location.executable
    if not resolved:
        if location.configured is not None:
            detail = f"ASEPRITE_PATH={location.configured!r} not found"
        else:
            detail = "not found in PATH or standard install locations"
        pytest.fail(
            f"Native Aseprite tests require a working Aseprite binary ({detail}). "
            "Set ASEPRITE_PATH in environment or repo .env, or add aseprite to PATH.",
            pytrace=False,
        )
    try:
        completed = subprocess.run(
            [resolved, "--version"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}),
        )
    except OSError as exc:
        pytest.fail(
            f"Native Aseprite tests could not execute ASEPRITE_PATH={resolved!r}: {exc}",
            pytrace=False,
        )
    if completed.returncode != 0:
        detail = (completed.stdout + completed.stderr).strip()
        pytest.fail(
            f"Native Aseprite binary exited with code {completed.returncode} (ASEPRITE_PATH={resolved!r}): {detail}",
            pytrace=False,
        )
    return resolved


def frame_image(filename, frame_index, directory):
    """Read the saved project using Aseprite CLI, independently of tool export."""
    with tempfile.TemporaryDirectory(dir=directory) as staging:
        output = Path(staging) / "frame.png"
        result = subprocess.run(
            [_aseprite_executable(), "--batch", str(filename),
             "--frame-range", f"{frame_index - 1},{frame_index - 1}",
             "--save-as", str(output)],
            capture_output=True, encoding="utf-8", errors="replace", timeout=30,
            **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}),
        )
        assert result.returncode == 0, result.stdout + result.stderr
        produced = list(Path(staging).glob("frame*.png"))
        assert len(produced) == 1, produced
        with Image.open(produced[0]) as image:
            return image.convert("RGBA")


def render_gif_frames_cli(filename, directory) -> list[Image.Image]:
    """Render every frame of a GIF to RGBA via Aseprite CLI, independent of Pillow's GIF decoder."""
    with tempfile.TemporaryDirectory(dir=directory) as staging:
        output = Path(staging) / "frame.png"
        result = subprocess.run(
            [_aseprite_executable(), "--batch", str(filename), "--save-as", str(output)],
            capture_output=True, encoding="utf-8", errors="replace", timeout=30,
            **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}),
        )
        assert result.returncode == 0, result.stdout + result.stderr
        produced = sorted(
            Path(staging).glob("frame*.png"),
            key=lambda p: int(p.stem.removeprefix("frame") or "0"),
        )
        assert produced, f"No frames rendered from GIF {filename}"
        frames = []
        for item in produced:
            with Image.open(item) as image:
                frames.append(image.convert("RGBA"))
        return frames


def decode_gif_binary(path: str | Path) -> dict:
    """Parse raw GIF87a/GIF89a binary blocks directly without Pillow or aseprite_mcp.core.gif."""
    raw = Path(path).read_bytes()
    assert len(raw) >= 13 and raw[:6] in (b"GIF87a", b"GIF89a"), f"Invalid GIF header in {path}"
    width, height, packed, _, _ = struct.unpack_from("<HHBBB", raw, 6)
    cursor = 13
    if packed & 0x80:
        gct_entries = 1 << ((packed & 0x07) + 1)
        cursor += 3 * gct_entries

    def skip_sub_blocks(pos: int) -> tuple[list[bytes], int]:
        blocks: list[bytes] = []
        while True:
            size = raw[pos]
            pos += 1
            if size == 0:
                return blocks, pos
            blocks.append(raw[pos:pos + size])
            pos += size

    durations_ms: list[int | None] = []
    frame_bounds: list[tuple[int, int, int, int]] = []
    gce_transparency_flags: list[bool] = []
    loop: int | None = None
    pending_duration: int | None = None
    pending_transparent = False

    while cursor < len(raw):
        introducer = raw[cursor]
        cursor += 1
        if introducer == 0x3B:
            break
        if introducer == 0x21:
            label = raw[cursor]
            cursor += 1
            blocks, cursor = skip_sub_blocks(cursor)
            if label == 0xF9 and blocks and len(blocks[0]) == 4:
                gce_packed, delay_cs, _ = struct.unpack("<BHB", blocks[0])
                pending_duration = delay_cs * 10
                pending_transparent = bool(gce_packed & 0x01)
            elif label == 0xFF and len(blocks) >= 2 and blocks[0] in (b"NETSCAPE2.0", b"ANIMEXTS1.0"):
                sub = blocks[1]
                if len(sub) >= 3 and sub[0] == 0x01:
                    loop = int.from_bytes(sub[1:3], "little")
        elif introducer == 0x2C:
            left, top, frame_w, frame_h, img_packed = struct.unpack_from("<HHHHB", raw, cursor)
            cursor += 9
            if img_packed & 0x80:
                lct_entries = 1 << ((img_packed & 0x07) + 1)
                cursor += 3 * lct_entries
            cursor += 1  # LZW minimum code size
            _, cursor = skip_sub_blocks(cursor)
            durations_ms.append(pending_duration)
            frame_bounds.append((left, top, frame_w, frame_h))
            gce_transparency_flags.append(pending_transparent)
            pending_duration = None
            pending_transparent = False
        else:
            raise AssertionError(f"Unexpected GIF block introducer 0x{introducer:02x} at byte {cursor - 1}")

    return {
        "width": width,
        "height": height,
        "frame_count": len(durations_ms),
        "durations_ms": durations_ms,
        "loop": loop,
        "has_transparency": any(gce_transparency_flags),
        "frame_bounds": frame_bounds,
    }


def build_png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def parse_png_binary(path: str | Path) -> dict:
    """Parse raw PNG binary chunks and verify every CRC-32 independently of Pillow."""
    raw = Path(path).read_bytes()
    assert raw.startswith(PNG_SIGNATURE), f"Missing PNG signature in {path}"
    cursor = len(PNG_SIGNATURE)
    chunks: list[tuple[bytes, bytes]] = []
    while cursor < len(raw):
        assert cursor + 8 <= len(raw), "Truncated PNG chunk header"
        length, chunk_type = struct.unpack_from(">I4s", raw, cursor)
        cursor += 8
        data = raw[cursor:cursor + length]
        assert len(data) == length, f"Truncated PNG chunk {chunk_type!r}"
        cursor += length
        (expected_crc,) = struct.unpack_from(">I", raw, cursor)
        cursor += 4
        actual_crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
        assert actual_crc == expected_crc, f"CRC mismatch in chunk {chunk_type!r}"
        chunks.append((chunk_type, data))
        if chunk_type == b"IEND":
            break

    assert chunks and chunks[0][0] == b"IHDR" and chunks[-1][0] == b"IEND", [c[0] for c in chunks]
    width, height, bit_depth, color_type, compression, filter_method, interlace = struct.unpack(
        ">IIBBBBB", chunks[0][1]
    )
    by_type: dict[bytes, list[bytes]] = {}
    for chunk_type, data in chunks:
        by_type.setdefault(chunk_type, []).append(data)

    plte_raw = by_type.get(b"PLTE", [b""])[0]
    assert len(plte_raw) % 3 == 0
    palette = [tuple(plte_raw[i:i + 3]) for i in range(0, len(plte_raw), 3)]
    trns = by_type.get(b"tRNS", [None])[0]

    return {
        "byte_size": len(raw),
        "width": width,
        "height": height,
        "bit_depth": bit_depth,
        "color_type": color_type,
        "compression": compression,
        "filter_method": filter_method,
        "interlace": interlace,
        "palette": palette,
        "trns": trns,
        "chunk_order": [chunk_type.decode("ascii") for chunk_type, _ in chunks],
        "chunks_by_type": {k.decode("ascii"): v for k, v in by_type.items()},
    }


def write_indexed_png(
    path: str | Path,
    width: int,
    height: int,
    bit_depth: int,
    palette_rgba: list[tuple[int, int, int, int]],
    rows_indices: list[list[int]],
    extra_chunks: list[tuple[bytes, bytes]] | None = None,
) -> None:
    """Construct a valid PNG-3 (indexed) file with exact bit depth, PLTE, tRNS, and optional metadata chunks."""
    assert bit_depth in (1, 2, 4, 8)
    assert len(rows_indices) == height and all(len(row) == width for row in rows_indices)
    ihdr = struct.pack(">IIBBBBB", width, height, bit_depth, 3, 0, 0, 0)
    plte = bytes(channel for r, g, b, _ in palette_rgba for channel in (r, g, b))
    alphas = [a for _, _, _, a in palette_rgba]
    while alphas and alphas[-1] == 255:
        alphas.pop()

    scanlines = bytearray()
    pixels_per_byte = 8 // bit_depth
    for row in rows_indices:
        scanlines.append(0)  # Filter type 0 (None)
        if bit_depth == 8:
            scanlines.extend(row)
        else:
            for start in range(0, width, pixels_per_byte):
                packed = 0
                for offset in range(pixels_per_byte):
                    idx = row[start + offset] if start + offset < width else 0
                    shift = 8 - bit_depth * (offset + 1)
                    packed |= idx << shift
                scanlines.append(packed)

    parts = [PNG_SIGNATURE, build_png_chunk(b"IHDR", ihdr)]
    for chunk_type, data in extra_chunks or ():
        parts.append(build_png_chunk(chunk_type, data))
    parts.append(build_png_chunk(b"PLTE", plte))
    if alphas:
        parts.append(build_png_chunk(b"tRNS", bytes(alphas)))
    parts.append(build_png_chunk(b"IDAT", zlib.compress(bytes(scanlines), 9)))
    parts.append(build_png_chunk(b"IEND", b""))
    Path(path).write_bytes(b"".join(parts))


@contextmanager
def connected_server(*, env=None, code=None, cwd=REPO_ROOT, protocol_version="2025-11-25"):
    environment = dict(os.environ, PYTHONPATH=REPO_ROOT, PYTHONDONTWRITEBYTECODE="1") | (env or {})
    command = [sys.executable, "-B", "-m", "aseprite_mcp"] if code is None else [sys.executable, "-B", "-c", code]
    client_info = {"name": "workflow-test", "version": "1"}
    client_meta = {
        "io.modelcontextprotocol/protocolVersion": protocol_version,
        "io.modelcontextprotocol/clientInfo": client_info,
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as diagnostics:
        server = subprocess.Popen(
            command, cwd=cwd, env=environment,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=diagnostics,
            text=True, encoding="utf-8",
        )
        responses = queue.Queue()
        pending = {}

        def read_lines():
            try:
                for line in server.stdout:
                    responses.put(json.loads(line))
            except (ValueError, OSError) as error:
                responses.put(error)
            finally:
                responses.put(None)

        reader = threading.Thread(target=read_lines, daemon=True)
        reader.start()

        def send(method, params, request_id=None):
            if protocol_version == "2026-07-28":
                params = params | {"_meta": client_meta}
            request = {"jsonrpc": "2.0", "method": method, "params": params}
            if request_id is not None:
                request["id"] = request_id
            server.stdin.write(json.dumps(request) + "\n")
            server.stdin.flush()

        def receive(request_id, *, expect_error=False):
            deadline = time.monotonic() + RESPONSE_TIMEOUT_SECONDS
            while request_id not in pending:
                try:
                    response = responses.get(timeout=max(0.01, deadline - time.monotonic()))
                except queue.Empty:
                    diagnostics.seek(0)
                    pytest.fail(f"No response for {request_id}: {diagnostics.read()}")
                if isinstance(response, Exception):
                    raise response
                if response is None:
                    diagnostics.seek(0)
                    pytest.fail(f"Server closed before response {request_id}: {diagnostics.read()}")
                if "id" in response:
                    pending[response["id"]] = response
            response = pending.pop(request_id)
            if expect_error:
                assert "error" in response and "result" not in response, response
                return response["error"]
            assert "error" not in response, response
            return response["result"]

        try:
            if protocol_version == "2026-07-28":
                send("server/discover", {}, 0)
                discover = receive(0)
                assert protocol_version in discover["supportedVersions"]
                assert discover["resultType"] == "complete"
                assert "tools" in discover["capabilities"]
            else:
                send("initialize", {"protocolVersion": protocol_version, "capabilities": {}, "clientInfo": client_info}, 0)
                initialized = receive(0)
                assert initialized["protocolVersion"] == protocol_version
                assert initialized["instructions"] == (Path(REPO_ROOT) / "aseprite_mcp" / "instructions.md").read_text(encoding="utf-8").strip()
                send("notifications/initialized", {})
            yield send, receive
            server.stdin.close()
            assert server.wait(timeout=RESPONSE_TIMEOUT_SECONDS) == 0
        finally:
            if server.poll() is None:
                server.kill()
                server.wait(timeout=5)
            if not server.stdin.closed:
                server.stdin.close()
            reader.join(timeout=5)
            server.stdout.close()


def call(send, receive, name, arguments, request_id=1, *, expect_error=False):
    send("tools/call", {"name": name, "arguments": arguments}, request_id)
    return receive(request_id, expect_error=expect_error)


def paint(filename, layer="ink", frame=1):
    from aseprite_mcp.tools import sprite_map

    run(sprite_map.draw_sprite_maps(filename=filename, maps=map_edits([{
        "layer_name": layer, "frame_index": frame,
        "rows": ["A..", ".B."], "palette": {"A": "#ff0000", "B": "#00ff00"},
    }])))


def payload(output):
    """Consume the same successful result data used by protocol clients."""
    if isinstance(output, CallToolResult):
        return output.structured_content["data"]
    return output.model_dump(mode="json")["data"]
