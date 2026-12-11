"""Shared hex-colour parsing for tool modules.

Accepts #RGB, #RGBA, #RRGGBB, #RRGGBBAA (with or without the leading '#')
and returns (r, g, b, a). Alpha defaults to 255 when not supplied. This is
the single source of truth that replaces the per-module _parse_hex_color
copies (which only handled #RRGGBB and hardcoded full alpha).
"""


def parse_hex_color(value: str) -> tuple[int, int, int, int] | None:
    """Parse a hex colour string into an (r, g, b, a) tuple, or None."""
    if not value:
        return None
    h = value.strip().lstrip("#")
    if len(h) in (3, 4):
        h = "".join(c * 2 for c in h)
    if len(h) not in (6, 8):
        return None
    try:
        r = int(h[0:2], 16)
        g = int(h[2:4], 16)
        b = int(h[4:6], 16)
        a = int(h[6:8], 16) if len(h) == 8 else 255
    except ValueError:
        return None
    return r, g, b, a



def parse_hex_rgb(value: str) -> tuple[int, int, int] | None:
    rgba = parse_hex_color(value)
    if rgba is not None:
        red, green, blue, _ = rgba
        return red, green, blue
    return None


def _linear_channel(value: int) -> float:
    srgb = value / 255
    if srgb <= 0.04045:
        return srgb / 12.92
    return ((srgb + 0.055) / 1.055) ** 2.4


_LINEAR_CHANNELS = tuple(map(_linear_channel, range(256)))


def relative_luminance(red: int, green: int, blue: int) -> float:
    return 0.2126 * _LINEAR_CHANNELS[red] + 0.7152 * _LINEAR_CHANNELS[green] + 0.0722 * _LINEAR_CHANNELS[blue]


def encode_srgb_channel(linear: float) -> int:
    srgb = 12.92 * linear if linear <= 0.0031308 else 1.055 * linear ** (1 / 2.4) - 0.055
    return round(255 * srgb)
