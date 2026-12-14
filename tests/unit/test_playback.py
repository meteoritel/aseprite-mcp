"""Animation direction decisions stay independent of GIF and Minecraft encoders."""

import pytest

from aseprite_mcp.core.playback import playback_indices

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(("direction", "expected"), [
    ("forward", [0, 1, 2]),
    ("reverse", [2, 1, 0]),
    ("pingpong", [0, 1, 2, 1]),
    ("pingpong_reverse", [2, 1, 0, 1]),
])
def test_playback_indices_follow_tag_direction(direction, expected):
    assert playback_indices(3, direction) == expected


@pytest.mark.parametrize("direction", ["forward", "reverse", "pingpong", "pingpong_reverse"])
def test_playback_indices_do_not_repeat_a_single_frame(direction):
    assert playback_indices(1, direction) == [0]
