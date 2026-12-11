"""Read the playback and pixels of encoded GIF artifacts."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from PIL import Image, ImageSequence
from mcp.server.mcpserver.exceptions import ToolError

from .results import GifArtifact


def is_gif(path: str | Path) -> bool:
    return Path(path).suffix.lower() == ".gif"


@contextmanager
def open_gif(path: Path) -> Iterator[Image.Image]:
    try:
        with Image.open(path, formats=("GIF",)) as image:
            yield image
    except (OSError, Image.DecompressionBombError) as exc:
        raise ToolError(f"Could not read GIF '{path}': {exc}") from exc


def read_gif(path: Path, *, published_path: Path | None = None) -> GifArtifact:
    with open_gif(path) as image:
        loop = image.info.get("loop")
        durations = []
        has_transparency = False
        for frame in ImageSequence.Iterator(image):
            durations.append(frame.info.get("duration"))
            if has_transparency:
                frame.load()
            else:
                has_transparency = frame.convert("RGBA").getchannel("A").getextrema()[0] == 0
        return GifArtifact(
            filename=str(published_path or path), width=image.width, height=image.height,
            frame_count=len(durations), durations_ms=durations, loop=loop, has_transparency=has_transparency,
        )
