"""Verified Java Edition features from the offline release table."""

from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import AfterValidator, ValidationError

from ..contracts import ContractModel, PositiveInt

Feature = Literal["plant", "block", "gui"]
DEFAULT_MINECRAFT_VERSION = "1.21.1"
VERSION_MAP_SCHEMA_VERSION = 2
VERSION_MAP_PATH = Path(__file__).with_name("versions.json")


def parse_release_version_key(version: str) -> tuple[int, int, int] | None:
    """Parse a strict Java Edition release identifier such as '1.21' or '1.21.1'."""
    parts = version.split(".")
    if len(parts) not in (2, 3):
        return None
    if any(not part.isdigit() or (len(part) > 1 and part.startswith("0")) for part in parts):
        return None
    major = int(parts[0])
    minor = int(parts[1])
    patch = int(parts[2]) if len(parts) == 3 else 0
    return major, minor, patch


def _release_id(value: str) -> str:
    if parse_release_version_key(value) is None:
        raise ValueError(f"Invalid Java Edition release version {value!r}")
    return value


ReleaseId = Annotated[str, AfterValidator(_release_id)]


class ReleaseInfo(ContractModel):
    resource_pack_format: PositiveInt
    verified: frozenset[Feature]


class MinecraftVersionMap(ContractModel):
    schema_version: Literal[VERSION_MAP_SCHEMA_VERSION]
    default_version: ReleaseId
    min_release_version: ReleaseId
    versions: dict[ReleaseId, ReleaseInfo]

    def supported_versions(self, feature: Feature) -> tuple[str, ...]:
        return tuple(name for name, info in self.versions.items() if feature in info.verified)


@dataclass(frozen=True, slots=True)
class MinecraftRelease:
    version: str
    resource_pack_format: int


def load_version_map(path: Path = VERSION_MAP_PATH) -> MinecraftVersionMap:
    try:
        return MinecraftVersionMap.model_validate_json(path.read_bytes(), strict=True)
    except (OSError, ValidationError) as exc:
        raise ToolError(f"Cannot load Minecraft version map '{path}': {exc}") from exc


@cache
def _default_version_map() -> MinecraftVersionMap:
    return load_version_map()


def resolve_minecraft_version(
    minecraft_version: str = DEFAULT_MINECRAFT_VERSION, *, feature: Feature,
    version_map: MinecraftVersionMap | None = None,
) -> MinecraftRelease:
    releases = _default_version_map() if version_map is None else version_map
    info = releases.versions.get(minecraft_version)
    if info is None or feature not in info.verified:
        supported = ", ".join(releases.supported_versions(feature))
        raise ToolError(
            f"Unsupported Minecraft Java Edition version {minecraft_version!r} for {feature}. "
            f"Verified versions: {supported}"
        )
    return MinecraftRelease(minecraft_version, info.resource_pack_format)
