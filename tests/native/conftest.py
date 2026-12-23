"""Fail-fast Aseprite binary check and immutable master animated fixture for native tests."""

from pathlib import Path
import shutil

import pytest

from aseprite_mcp.tools import animation, canvas, sprite_map
from support import digest, map_edits, run, verify_aseprite_binary

_VERIFIED_EXE: str | None = None


@pytest.fixture(autouse=True)
def require_working_aseprite():
    global _VERIFIED_EXE
    import os

    current = os.getenv("ASEPRITE_PATH", "aseprite")
    if _VERIFIED_EXE != current:
        verify_aseprite_binary(current)
        _VERIFIED_EXE = current


@pytest.fixture(scope="session")
def master_animated_project(tmp_path_factory):
    """Build a 4-frame RGB master sprite in minimal batch commits and guard its immutability."""
    directory = tmp_path_factory.mktemp("master-animated")
    master_path = directory / "master_animated.aseprite"
    run(canvas.create_canvas(16, 16, filename=str(master_path)))
    run(animation.add_frames(filename=str(master_path), count=3, duration_ms=100))
    run(sprite_map.draw_sprite_maps(
        filename=str(master_path),
        maps=map_edits([
            {"layer_name": "ink", "frame_index": frame, "rows": ["A"], "palette": {"A": colour}}
            for frame, colour in enumerate(("#ff0000", "#00ff00", "#0000ff", "#ffff00"), 1)
        ]),
    ))
    run(animation.set_frame_durations(
        filename=str(master_path),
        frames=[
            animation.FrameDurationEdit(frame_index=frame, duration_ms=duration)
            for frame, duration in ((2, 50), (3, 100), (4, 150))
        ],
    ))
    expected_digest = digest(master_path)
    yield master_path, expected_digest
    assert digest(master_path) == expected_digest, "Immutable master_animated_project was mutated!"


@pytest.fixture
def animated_project(master_animated_project, tmp_path):
    """Copy the immutable master animated sprite into the test's isolated temporary directory."""
    master_path, expected_digest = master_animated_project
    assert digest(master_path) == expected_digest
    destination = Path(tmp_path) / "animated_copy.aseprite"
    shutil.copyfile(master_path, destination)
    return str(destination)
