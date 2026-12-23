"""Minecraft texture sidecar and strip rules are verified on real files without Aseprite."""

import json

from mcp.server.mcpserver.exceptions import ToolError
import pytest

from aseprite_mcp.core.static_delivery import check_static_sidecar
from aseprite_mcp.core.minecraft.texture import (
    build_animation_metadata, read_strip_metadata,
)

pytestmark = pytest.mark.unit


def _frames(width, height, durations):
    return [
        {"frame": {"x": 0, "y": index * height, "w": width, "h": height},
         "duration": duration, "rotated": False, "trimmed": False}
        for index, duration in enumerate(durations)
    ]


def _write_sheet(path, frames):
    path.write_text(json.dumps({"frames": frames}), encoding="utf-8")


def test_build_animation_metadata_uses_physical_indexes_and_exact_ticks():
    metadata = build_animation_metadata(16, 16, [50, 100, 150], "pingpong_reverse")
    assert metadata == {"animation": {
        "width": 16, "height": 16, "interpolate": False,
        "frames": [
            {"index": 2, "time": 3}, {"index": 1, "time": 2},
            {"index": 0, "time": 1}, {"index": 1, "time": 2},
        ],
    }}


@pytest.mark.parametrize("case", ["missing", "empty-object", "texture-object"])
def test_static_sidecar_accepts_absent_or_non_animation_metadata(tmp_path, case):
    sidecar = tmp_path / "texture.png.mcmeta"
    if case == "empty-object":
        sidecar.write_text("{}\r\n", encoding="utf-8")
    elif case == "texture-object":
        sidecar.write_text('{"texture": {"blur": true}}\n', encoding="utf-8")
    before = sidecar.read_bytes() if sidecar.exists() else None

    check_static_sidecar(sidecar)

    assert (sidecar.read_bytes() if sidecar.exists() else None) == before


@pytest.mark.parametrize(("case", "reason"), [
    ("directory", "Could not read existing metadata"),
    ("invalid-utf8", "Could not read existing metadata"),
    ("invalid-json", "Invalid JSON metadata"),
    ("array", "Expected a JSON object"),
    ("animation", "conflicts with existing animation metadata"),
])
def test_static_sidecar_rejects_unusable_existing_metadata(tmp_path, case, reason):
    sidecar = tmp_path / "texture.png.mcmeta"
    if case == "directory":
        sidecar.mkdir()
    else:
        content = {
            "invalid-utf8": b"\xff",
            "invalid-json": b"{bad",
            "array": b"[]",
            "animation": b'{"animation": {}}',
        }[case]
        sidecar.write_bytes(content)

    with pytest.raises(ToolError) as error:
        check_static_sidecar(sidecar)
    assert reason in str(error.value)
    assert str(sidecar) in str(error.value) and "Repair the sidecar" in str(error.value)


@pytest.mark.parametrize(("corrupt", "reason"), [
    ("invalid-json", "invalid sheet metadata"),
    ("frame-count", "invalid sheet metadata"),
    ("frame-map", "invalid Minecraft frame metadata"),
    ("rectangle", "invalid Minecraft frame layout or duration"),
    ("duration", "invalid Minecraft frame layout or duration"),
    ("rotated", "invalid Minecraft frame layout or duration"),
])
def test_strip_metadata_requires_requested_frames_and_geometry(tmp_path, corrupt, reason):
    path = tmp_path / "sheet.json"
    durations = [50, 100]
    frames = _frames(2, 3, durations)
    if corrupt == "invalid-json":
        path.write_text("{broken", encoding="utf-8")
    elif corrupt == "frame-count":
        _write_sheet(path, frames[:1])
    elif corrupt == "frame-map":
        _write_sheet(path, {"first": frames[0], "second": frames[1]})
    else:
        if corrupt == "rectangle":
            frames[1]["frame"]["y"] = 2
        elif corrupt == "duration":
            frames[1]["duration"] = 50
        else:
            frames[1]["rotated"] = True
        _write_sheet(path, frames)

    with pytest.raises(ToolError) as error:
        read_strip_metadata(path, 2, 3, durations)
    assert reason in str(error.value)


def test_strip_metadata_accepts_the_generated_vertical_layout(tmp_path):
    path = tmp_path / "sheet.json"
    _write_sheet(path, _frames(2, 3, [50, 100]))
    assert read_strip_metadata(path, 2, 3, [50, 100]) is None
