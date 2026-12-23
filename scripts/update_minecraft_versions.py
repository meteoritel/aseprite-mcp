"""Maintain aseprite_mcp/core/minecraft_versions.json from Java Edition release records.

This maintenance script collects objective Java Edition release metadata (official release
versions >= 1.20.1 and their client resource pack format numbers). Plant and block profiles are preserved
independently. New releases require explicit verification for each model family.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterable, Mapping
import io
import json
from pathlib import Path
import sys
from typing import Any
from urllib.request import urlopen
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from aseprite_mcp.core.minecraft_version import (
    DEFAULT_MINECRAFT_VERSION,
    VERSION_MAP_PATH,
    VERSION_MAP_SCHEMA_VERSION,
    parse_release_version_key,
)

MOJANG_MANIFEST_URL = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
DEFAULT_MIN_RELEASE_VERSION = "1.20.1"


def _extract_resource_pack_format(record: Mapping[str, Any]) -> int | None:
    direct = record.get("resource_pack_format")
    if type(direct) is int and direct >= 1:
        return direct

    pack_version = record.get("pack_version")
    if isinstance(pack_version, Mapping):
        resource = pack_version.get("resource")
        if type(resource) is int and resource >= 1:
            return resource
        resource_major = pack_version.get("resource_major")
        if type(resource_major) is int and resource_major >= 1:
            return resource_major
    return None


def merge_release_versions(
    existing_map: Mapping[str, Any] | None,
    release_records: Iterable[Mapping[str, Any]],
    *,
    min_release_version: str = DEFAULT_MIN_RELEASE_VERSION,
    default_version: str = DEFAULT_MINECRAFT_VERSION,
) -> dict[str, Any]:
    """Merge objective release metadata into the version map while preserving verification state."""
    min_key = parse_release_version_key(min_release_version)
    if min_key is None:
        raise ValueError(f"Invalid min_release_version: {min_release_version!r}")

    existing_versions: dict[str, dict[str, Any]] = {}
    if existing_map is not None:
        raw_existing = existing_map.get("versions", {})
        if not isinstance(raw_existing, Mapping):
            raise ValueError("Existing version map has invalid 'versions' field")
        for version_id, info in raw_existing.items():
            if not isinstance(version_id, str) or not isinstance(info, Mapping):
                raise ValueError(f"Invalid existing entry for {version_id!r}")
            existing_versions[version_id] = {
                "resource_pack_format": info["resource_pack_format"],
                "plant_profile": info.get("plant_profile"),
                "block_profile": info.get("block_profile"),
            }

    merged = dict(existing_versions)
    for record in release_records:
        if record.get("type", "release") != "release":
            continue
        version_id = record.get("id") or record.get("version")
        if not isinstance(version_id, str):
            continue
        version_key = parse_release_version_key(version_id)
        if version_key is None or version_key < min_key:
            continue

        resource_pack_format = _extract_resource_pack_format(record)
        if resource_pack_format is None:
            raise ValueError(f"Missing valid resource_pack_format for release {version_id!r}")

        previous = existing_versions.get(version_id)
        plant_profile = previous["plant_profile"] if previous is not None else None
        merged[version_id] = {
            "resource_pack_format": resource_pack_format,
            "plant_profile": plant_profile,
            "block_profile": previous["block_profile"] if previous is not None else None,
        }

    ordered_versions = {
        version_id: merged[version_id]
        for version_id in sorted(merged, key=lambda item: parse_release_version_key(item) or (0, 0, 0))
    }
    return {
        "schema_version": VERSION_MAP_SCHEMA_VERSION,
        "default_version": default_version,
        "min_release_version": min_release_version,
        "versions": ordered_versions,
    }


def _fetch_json(url: str) -> dict[str, Any]:
    with urlopen(url, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_mojang_release_records(
    *,
    manifest_url: str = MOJANG_MANIFEST_URL,
    min_release_version: str = DEFAULT_MIN_RELEASE_VERSION,
) -> list[dict[str, Any]]:
    """Fetch official Java Edition release versions and client resource pack formats from Mojang."""
    min_key = parse_release_version_key(min_release_version)
    if min_key is None:
        raise ValueError(f"Invalid min_release_version: {min_release_version!r}")

    manifest = _fetch_json(manifest_url)
    records: list[dict[str, Any]] = []
    for entry in manifest.get("versions", []):
        if entry.get("type") != "release":
            continue
        version_id = entry.get("id")
        if not isinstance(version_id, str):
            continue
        version_key = parse_release_version_key(version_id)
        if version_key is None or version_key < min_key:
            continue

        version_meta = _fetch_json(entry["url"])
        client_url = version_meta["downloads"]["client"]["url"]
        with urlopen(client_url, timeout=60) as jar_response:
            jar_bytes = jar_response.read()
        with zipfile.ZipFile(io.BytesIO(jar_bytes)) as archive:
            version_json = json.loads(archive.read("version.json").decode("utf-8"))
        resource_pack_format = _extract_resource_pack_format(version_json)
        if resource_pack_format is None:
            raise ValueError(f"Could not find resource pack format in client version.json for {version_id!r}")
        records.append({
            "id": version_id,
            "type": "release",
            "resource_pack_format": resource_pack_format,
        })
    return records


def update_version_map_file(
    release_records: Iterable[Mapping[str, Any]],
    *,
    output_path: Path = VERSION_MAP_PATH,
    min_release_version: str = DEFAULT_MIN_RELEASE_VERSION,
    default_version: str = DEFAULT_MINECRAFT_VERSION,
) -> dict[str, Any]:
    """Read an existing version map if present, merge release records, and write deterministic JSON."""
    existing = json.loads(output_path.read_text(encoding="utf-8")) if output_path.exists() else None
    updated = merge_release_versions(
        existing,
        release_records,
        min_release_version=min_release_version,
        default_version=default_version,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(updated, indent=2) + "\n", encoding="utf-8")
    return updated


def _load_records_from_file(input_path: Path) -> list[dict[str, Any]]:
    payload = json.loads(input_path.read_text(encoding="utf-8"))
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict) and isinstance(payload.get("versions"), list):
        return payload["versions"]
    raise ValueError("Input JSON must be a list of release objects or an object with a 'versions' list")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Update the local Minecraft Java Edition version mapping.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", type=Path, help="Local JSON file containing release version records.")
    source.add_argument("--fetch", action="store_true", help="Fetch release metadata from Mojang version manifest.")
    parser.add_argument("--output", type=Path, default=VERSION_MAP_PATH, help="Target minecraft_versions.json path.")
    parser.add_argument("--min-version", default=DEFAULT_MIN_RELEASE_VERSION, help="Minimum Java Edition release version.")
    args = parser.parse_args(argv)

    records = (
        _load_records_from_file(args.input)
        if args.input is not None
        else fetch_mojang_release_records(min_release_version=args.min_version)
    )
    updated = update_version_map_file(records, output_path=args.output, min_release_version=args.min_version)
    print(f"Updated {args.output} with {len(updated['versions'])} release versions.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
