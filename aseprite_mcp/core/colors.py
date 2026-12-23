"""Decode hex colors and compute sRGB luminance."""

import re

HEX_COLOR_PATTERN = r"^\s*#*(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\s*$"


def hex_rgba(value: str) -> tuple[int, int, int, int]:
    """Decode a validated HexColor."""
    digits = value.strip().lstrip("#")
    if len(digits) in (3, 4):
        digits = "".join(c * 2 for c in digits)
    red, green, blue, alpha = bytes.fromhex(digits.ljust(8, "f"))
    return red, green, blue, alpha


def parse_hex_color(value: str) -> tuple[int, int, int, int] | None:
    return hex_rgba(value) if re.fullmatch(HEX_COLOR_PATTERN, value) else None


def hex_rgb(value: str) -> tuple[int, int, int]:
    return hex_rgba(value)[:3]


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
