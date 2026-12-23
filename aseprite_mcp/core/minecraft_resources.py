"""Shared Java Edition resource identifiers."""

from dataclasses import dataclass
from ntpath import isreserved
import re

from mcp.server.mcpserver.exceptions import ToolError

_RESOURCE_SEGMENT_RE = re.compile(r"^[a-z0-9._-]+$")


@dataclass(frozen=True, slots=True)
class ParsedBlockId:
    """Validated full Minecraft Java Edition block resource identifier (<namespace>:<path>)."""

    namespace: str
    resource_path: str

    @property
    def full_id(self) -> str:
        return f"{self.namespace}:{self.resource_path}"


def _validate_resource_segment(segment: str, context: str) -> None:
    if (
        not _RESOURCE_SEGMENT_RE.fullmatch(segment)
        or segment in (".", "..")
        or isreserved(segment)
        or isreserved(f"{segment}.png")
        or isreserved(f"{segment}.json")
    ):
        raise ToolError(f"Invalid Minecraft {context} segment {segment!r}: use lowercase [a-z0-9._-] without reserved names")


def parse_block_id(block_id: str) -> ParsedBlockId:
    """Parse and validate a full Minecraft block resource ID such as 'example:crops/tomato'."""
    parts = block_id.split(":")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ToolError(
            f"Invalid block_id {block_id!r}: expected '<namespace>:<path>', such as 'example:tomato' or 'example:crops/tomato'"
        )
    namespace, resource_path = parts
    _validate_resource_segment(namespace, "namespace")

    if resource_path.endswith((".png", ".json")):
        raise ToolError(
            f"Invalid block_id {block_id!r}: omit file extensions (.png/.json) from the resource path"
        )
    segments = resource_path.split("/")
    for segment in segments:
        _validate_resource_segment(segment, "resource path")

    return ParsedBlockId(namespace=namespace, resource_path=resource_path)
