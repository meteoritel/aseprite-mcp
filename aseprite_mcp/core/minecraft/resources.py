"""Shared Java Edition resource identifiers."""

from dataclasses import dataclass
from ntpath import isreserved
from pathlib import Path
from typing import Annotated
import re

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import AfterValidator, Field

from ..contracts import ContractModel, SliceNames, unique_items

_RESOURCE_SEGMENT_RE = re.compile(r"^[a-z0-9._-]+$")


@dataclass(frozen=True, slots=True)
class ParsedBlockId:
    """Validated full Minecraft Java Edition block resource identifier (<namespace>:<path>)."""

    namespace: str
    resource_path: str

    @property
    def full_id(self) -> str:
        return f"{self.namespace}:{self.resource_path}"

    def assets(self, root: Path) -> Path:
        return root / "assets" / self.namespace

    def texture(self, root: Path, name: str) -> Path:
        return self.assets(root) / "textures" / "block" / f"{name}.png"

    def model(self, root: Path, name: str) -> Path:
        return self.assets(root) / "models" / "block" / f"{name}.json"

    def blockstate(self, root: Path) -> Path:
        return self.assets(root) / "blockstates" / f"{self.resource_path}.json"


def _validate_resource_segment(segment: str, context: str) -> None:
    if (
        not _RESOURCE_SEGMENT_RE.fullmatch(segment)
        or segment in (".", "..")
        or isreserved(segment)
        or isreserved(f"{segment}.png")
        or isreserved(f"{segment}.json")
    ):
        raise ValueError(f"Invalid {context} {segment!r}. Use lowercase [a-z0-9._-] and avoid reserved names.")


def _resource_path(path: str) -> str:
    if path.endswith((".png", ".json")):
        raise ValueError("Omit file extensions from the Minecraft resource path")
    for segment in path.split("/"):
        _validate_resource_segment(segment, "resource path segment")
    return path


def _resource_names(names: list[str]) -> list[str]:
    for name in names:
        _validate_resource_segment(name, "slice name")
    return names


ResourceNames = Annotated[SliceNames, AfterValidator(_resource_names)]


class GuiSpriteTarget(ContractModel):
    slice_name: str = Field(min_length=1, description="Exact Aseprite slice name.")
    resource_path: Annotated[str, AfterValidator(_resource_path)] = Field(description="Lowercase relative GUI resource path without the .png extension.")

    def output_paths(self, directory: Path) -> tuple[Path, Path]:
        return directory / f"{self.resource_path}.png", directory / f"{self.resource_path}.png.mcmeta"


def _unique_targets(targets: list[GuiSpriteTarget]) -> list[GuiSpriteTarget]:
    unique_items([target.slice_name for target in targets])
    unique_items([target.resource_path for target in targets])
    return targets


GuiTargets = Annotated[list[GuiSpriteTarget], Field(min_length=1), AfterValidator(_unique_targets)]


def parse_block_id(block_id: str) -> ParsedBlockId:
    namespace, separator, resource_path = block_id.partition(":")
    if not separator:
        raise ToolError(f"Invalid block_id {block_id!r}. Use '<namespace>:<path>', e.g. 'example:crops/tomato'.")
    try:
        _validate_resource_segment(namespace, "namespace")
        _resource_path(resource_path)
    except ValueError as exc:
        raise ToolError(f"Invalid block_id {block_id!r}. {exc}") from exc
    return ParsedBlockId(namespace=namespace, resource_path=resource_path)
