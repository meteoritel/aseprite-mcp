"""Decode packed RGBA from Aseprite's region sampling."""

from pathlib import Path
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from .contracts import Region


MAX_REGION_BYTES = 16 * 1024 * 1024
MAX_REGION_PIXELS = MAX_REGION_BYTES // 4


class RegionBudgetError(ToolError):
    def __init__(
        self,
        region: Region,
        message: str = "Pixel region exceeds the read budget. Choose a smaller region.",
        *,
        rejection: Any | None = None,
    ):
        super().__init__(message)
        self.region = region
        self.rejection = rejection


def check_region_budget(region: Region, max_pixels: int) -> None:
    if region.width * region.height > max_pixels:
        raise RegionBudgetError(region)


def read_region_rgba(filename: Path, region: Region) -> bytes:
    expected = region.width * region.height * 4
    try:
        with filename.open("rb") as image:
            rgba = image.read(expected + 1)
    except OSError as exc:
        raise ToolError(f"Aseprite did not save readable RGBA pixels: {exc}") from exc
    if len(rgba) != expected:
        raise ToolError("Aseprite returned incomplete or oversized RGBA pixel data")
    return rgba


def region_pixels(rgba: bytes, width: int):
    return {
        (pixel % width, pixel // width): tuple(rgba[start:start + 4])
        for pixel, start in enumerate(range(0, len(rgba), 4))
    }
