"""Offline Minecraft Java Edition version mapping and template resource rules."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from mcp.server.mcpserver.exceptions import ToolError

PlantModelName = Literal["cross", "crop"]

DEFAULT_MINECRAFT_VERSION = "1.21.1"
VERSION_MAP_SCHEMA_VERSION = 1
VERSION_MAP_PATH = Path(__file__).resolve().with_name("minecraft_versions.json")


@dataclass(frozen=True, slots=True)
class PlantProfile:
    """Verified Java Edition plant resource and rendering rules shared by compatible releases."""

    name: str
    supported_models: tuple[PlantModelName, ...]
    parent_models: MappingProxyType[PlantModelName, str]
    texture_slots: MappingProxyType[PlantModelName, str]
    textures_dir: str
    models_dir: str
    blockstates_dir: str
    alpha_cutoff: float


@dataclass(frozen=True, slots=True)
class MinecraftVersionEntry:
    """One Java Edition release registered in the local version map."""

    version: str
    resource_pack_format: int
    plant_profile: str | None
    block_profile: str | None


@dataclass(frozen=True, slots=True)
class MinecraftPlantVersion:
    """Resolved verified Java Edition version with its active plant rules."""

    version: str
    resource_pack_format: int
    profile: PlantProfile

    def supports_model(self, model_name: PlantModelName) -> bool:
        return model_name in self.profile.supported_models

    def require_model(self, model_name: PlantModelName) -> None:
        if not self.supports_model(model_name):
            available = ", ".join(self.profile.supported_models)
            raise ToolError(
                f"Model template {model_name!r} is not supported for Minecraft Java Edition {self.version}. "
                f"Supported templates: {available}"
            )


@dataclass(frozen=True, slots=True)
class MinecraftVersionMap:
    """Parsed local version mapping table."""

    default_version: str
    min_release_version: str
    entries: MappingProxyType[str, MinecraftVersionEntry]

    def supported_versions(self) -> tuple[str, ...]:
        return tuple(
            entry.version
            for entry in self.entries.values()
            if entry.plant_profile is not None and entry.plant_profile in PLANT_PROFILES
        )


_JAVA_1_20_1_PROFILE = PlantProfile(
    name="java_1_20_1",
    supported_models=("cross", "crop"),
    parent_models=MappingProxyType[PlantModelName, str]({
        "cross": "minecraft:block/cross",
        "crop": "minecraft:block/crop",
    }),
    texture_slots=MappingProxyType[PlantModelName, str]({
        "cross": "cross",
        "crop": "crop",
    }),
    textures_dir="textures/block",
    models_dir="models/block",
    blockstates_dir="blockstates",
    alpha_cutoff=0.1,
)

PLANT_PROFILES: MappingProxyType[str, PlantProfile] = MappingProxyType({
    _JAVA_1_20_1_PROFILE.name: _JAVA_1_20_1_PROFILE,
})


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


def load_version_map(path: Path = VERSION_MAP_PATH) -> MinecraftVersionMap:
    """Load and validate a local Minecraft Java Edition version mapping JSON file."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise ToolError(f"Could not read Minecraft version map '{path}': {exc}") from exc

    if not isinstance(raw, dict):
        raise ToolError(f"Invalid Minecraft version map '{path}': expected a JSON object")
    if raw.get("schema_version") != VERSION_MAP_SCHEMA_VERSION:
        raise ToolError(
            f"Unsupported Minecraft version map schema_version {raw.get('schema_version')!r} in '{path}'"
        )

    default_version = raw.get("default_version")
    min_release_version = raw.get("min_release_version")
    raw_versions = raw.get("versions")
    if (
        not isinstance(default_version, str)
        or not isinstance(min_release_version, str)
        or not isinstance(raw_versions, dict)
    ):
        raise ToolError(f"Invalid Minecraft version map structure in '{path}'")

    parsed_entries: dict[str, MinecraftVersionEntry] = {}
    for version_id, info in raw_versions.items():
        if not isinstance(version_id, str) or parse_release_version_key(version_id) is None:
            raise ToolError(f"Invalid Java Edition release version {version_id!r} in '{path}'")
        if not isinstance(info, dict):
            raise ToolError(f"Invalid metadata for version {version_id!r} in '{path}'")
        pack_format = info.get("resource_pack_format")
        plant_profile = info.get("plant_profile")
        if type(pack_format) is not int or pack_format < 1:
            raise ToolError(f"Invalid resource_pack_format for version {version_id!r} in '{path}'")
        if plant_profile is not None and not isinstance(plant_profile, str):
            raise ToolError(f"Invalid plant_profile for version {version_id!r} in '{path}'")
        block_profile = info.get("block_profile")
        if block_profile is not None and not isinstance(block_profile, str):
            raise ToolError(f"Invalid block_profile for version {version_id!r}")
        parsed_entries[version_id] = MinecraftVersionEntry(
            version=version_id,
            resource_pack_format=pack_format,
            plant_profile=plant_profile,
            block_profile=block_profile,
        )

    return MinecraftVersionMap(
        default_version=default_version,
        min_release_version=min_release_version,
        entries=MappingProxyType(parsed_entries),
    )


@lru_cache(maxsize=1)
def _default_version_map() -> MinecraftVersionMap:
    return load_version_map(VERSION_MAP_PATH)


def list_supported_minecraft_versions(version_map: MinecraftVersionMap | None = None) -> tuple[str, ...]:
    resolved_map = _default_version_map() if version_map is None else version_map
    return resolved_map.supported_versions()


def resolve_minecraft_version(
    minecraft_version: str = DEFAULT_MINECRAFT_VERSION,
    *,
    version_map: MinecraftVersionMap | None = None,
) -> MinecraftPlantVersion:
    """Resolve a verified Java Edition release version or raise with the available list."""
    resolved_map = _default_version_map() if version_map is None else version_map
    supported = resolved_map.supported_versions()
    supported_text = ", ".join(supported)

    entry = resolved_map.entries.get(minecraft_version)
    if entry is None:
        raise ToolError(
            f"Unsupported Minecraft Java Edition version {minecraft_version!r}. "
            f"Only verified Java Edition release versions are supported: {supported_text}"
        )
    if entry.plant_profile is None:
        raise ToolError(
            f"Minecraft Java Edition version {minecraft_version!r} (resource_pack_format={entry.resource_pack_format}) "
            f"is recorded in the local map but not yet verified for plant models. "
            f"Available verified versions: {supported_text}"
        )
    profile = PLANT_PROFILES.get(entry.plant_profile)
    if profile is None:
        raise ToolError(
            f"Minecraft Java Edition version {minecraft_version!r} references unknown plant profile "
            f"{entry.plant_profile!r}. Available verified versions: {supported_text}"
        )
    return MinecraftPlantVersion(
        version=entry.version,
        resource_pack_format=entry.resource_pack_format,
        profile=profile,
    )

BLOCK_PROFILE = "java_1_21_1"


def resolve_block_version(version: str = DEFAULT_MINECRAFT_VERSION) -> MinecraftVersionEntry:
    entries = _default_version_map().entries
    entry = entries.get(version)
    if entry is None or entry.block_profile != BLOCK_PROFILE:
        supported = ", ".join(v.version for v in entries.values() if v.block_profile == BLOCK_PROFILE)
        raise ToolError(f"Unsupported Minecraft Java Edition block version {version!r}. Verified: {supported}")
    return entry
