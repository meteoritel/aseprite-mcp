"""Load and normalize static Minecraft Java Edition block model JSON files."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from ..commands import reject_traversal
from ..concurrency import Reservation
from ..file_publication import FileCondition, read_file
from ..static_textures import TextureDiagnostic
from .block import DIRECTIONS, TEMPLATES, BlockTemplate
from .custom_block import (
    Bindings, ModelElement, ModelFace, ModelPlan, ModelSpecSource, resolve_slot_bindings,
)
from .geometry import UV, FaceDirection, HorizontalFacing, Rotation, Vec3, build_element_quads, projected_uv
from .resources import ParsedBlockId, parse_block_id
from .version import MinecraftRelease, resolve_minecraft_version

_MAX_CACHE_ENTRIES = 64
_JSON_CACHE: OrderedDict[bytes, dict[str, Any]] = OrderedDict()

_NON_STATIC_PARENTS = frozenset({
    "minecraft:builtin/generated",
    "minecraft:builtin/entity",
    "minecraft:item/generated",
    "minecraft:item/handheld",
    "minecraft:item/handheld_rod",
    "minecraft:item/template_skull",
})
_DISPLAY_ONLY_VANILLA_PARENTS = frozenset({
    "minecraft:block/block",
    "minecraft:block/thin_block",
})
_VALID_DIRECTIONS = frozenset(DIRECTIONS)
_VALID_FACE_ROTATIONS = frozenset({0, 90, 180, 270})


def infer_resource_root(model_path: Path) -> Path | None:
    """Infer the enclosing pack root containing 'assets/<ns>/models/...' from a model file path."""
    resolved = model_path.resolve()
    parts = resolved.parts
    for index in range(len(parts) - 3, 0, -1):
        if parts[index].lower() == "assets" and parts[index + 2].lower() == "models":
            return Path(*parts[:index])
    return None


def resolve_resource_roots(locks: Reservation, model_path: Path, resource_roots: Sequence[str] | None) -> list[Path]:
    """Validate explicit local resource roots and append any inferred enclosing pack root."""
    roots: list[Path] = []
    seen: set[str] = set()

    def add_root(path: Path) -> None:
        resolved = path.resolve()
        key = os.path.normcase(str(resolved))
        if key not in seen:
            seen.add(key)
            roots.append(resolved)

    for raw in resource_roots or ():
        resolved = Path(locks.source(raw, anchor=False))
        if not resolved.is_dir():
            raise ToolError(f"resource_roots entry must be an existing directory: {resolved}")
        add_root(resolved)

    inferred = infer_resource_root(model_path)
    if inferred is not None and inferred.is_dir():
        add_root(inferred)
    return roots


def _parse_resource_ref(raw: str, *, context: str) -> ParsedBlockId:
    if not isinstance(raw, str) or not raw.strip():
        raise ToolError(f"Invalid {context}: expected a non-empty Minecraft resource ID")
    cleaned = raw.strip()
    if ":" not in cleaned:
        cleaned = f"minecraft:{cleaned}"
    return parse_block_id(cleaned)


def _safe_asset_file(root: Path, resource: ParsedBlockId, category: str, suffix: str) -> Path:
    resolved_root = root.resolve()
    candidate = (resource.assets(resolved_root) / category / f"{resource.resource_path}{suffix}").resolve()
    if not candidate.is_relative_to(resolved_root):
        raise ToolError(f"Resolved asset escapes resource root '{resolved_root}': {candidate}")
    return candidate


def _find_asset_in_roots(
    locks: Reservation, roots: Sequence[Path], resource: ParsedBlockId, category: str, suffix: str,
) -> Path | None:
    for root in roots:
        candidate = _safe_asset_file(root, resource, category, suffix)
        locks.reserve(reads=[candidate])
        if candidate.is_file():
            return candidate
    return None


def _read_model_json_cached(path: Path, role: str) -> tuple[FileCondition, dict[str, Any]]:
    resolved = path.resolve()
    condition, content = read_file(resolved, role)
    digest = condition.version.digest
    cached = _JSON_CACHE.get(digest)
    if cached is not None:
        _JSON_CACHE.move_to_end(digest)
        return condition, cached
    try:
        parsed = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ToolError(f"Invalid model JSON '{resolved}': {exc}") from exc
    if not isinstance(parsed, dict):
        raise ToolError(f"Model JSON root must be an object: '{resolved}'")
    _JSON_CACHE[digest] = parsed
    while len(_JSON_CACHE) > _MAX_CACHE_ENTRIES:
        _JSON_CACHE.popitem(last=False)
    return condition, parsed


def _builtin_vanilla_elements(parent: ParsedBlockId) -> tuple[list[dict[str, Any]], dict[str, str]] | None:
    """Provide exact vanilla static geometry for standard cube/plant parents when vanilla assets are absent."""
    if parent.namespace != "minecraft" or not parent.resource_path.startswith("block/"):
        return None
    name = parent.resource_path.removeprefix("block/")
    if name in TEMPLATES:
        template: BlockTemplate = name  # type: ignore[assignment]
        rule = TEMPLATES[template]
        faces = {
            direction: {"texture": f"#{slot}", "cullface": direction}
            for direction, slot in rule.faces.items()
        }
        return [{"from": [0, 0, 0], "to": [16, 16, 16], "faces": faces}], {}
    if name == "cross":
        return [
            {
                "from": [0.8, 0, 8], "to": [15.2, 16, 8], "shade": False,
                "rotation": {"origin": [8, 8, 8], "axis": "y", "angle": 45, "rescale": True},
                "faces": {"north": {"uv": [0, 0, 16, 16], "texture": "#cross"}, "south": {"uv": [0, 0, 16, 16], "texture": "#cross"}},
            },
            {
                "from": [8, 0, 0.8], "to": [8, 16, 15.2], "shade": False,
                "rotation": {"origin": [8, 8, 8], "axis": "y", "angle": 45, "rescale": True},
                "faces": {"west": {"uv": [0, 0, 16, 16], "texture": "#cross"}, "east": {"uv": [0, 0, 16, 16], "texture": "#cross"}},
            },
        ], {}
    if name == "crop":
        return [
            {"from": [4, -1, 0], "to": [4, 15, 16], "shade": False,
             "faces": {"west": {"uv": [0, 0, 16, 16], "texture": "#crop"}, "east": {"uv": [16, 0, 0, 16], "texture": "#crop"}}},
            {"from": [12, -1, 0], "to": [12, 15, 16], "shade": False,
             "faces": {"west": {"uv": [16, 0, 0, 16], "texture": "#crop"}, "east": {"uv": [0, 0, 16, 16], "texture": "#crop"}}},
            {"from": [0, -1, 4], "to": [16, 15, 4], "shade": False,
             "faces": {"north": {"uv": [0, 0, 16, 16], "texture": "#crop"}, "south": {"uv": [16, 0, 0, 16], "texture": "#crop"}}},
            {"from": [0, -1, 12], "to": [16, 15, 12], "shade": False,
             "faces": {"north": {"uv": [16, 0, 0, 16], "texture": "#crop"}, "south": {"uv": [0, 0, 16, 16], "texture": "#crop"}}},
        ], {}
    return None


def _require_vec3(value: Any, label: str, *, min_val: float | None = None, max_val: float | None = None) -> Vec3:
    if not isinstance(value, list) or len(value) != 3:
        raise ToolError(f"{label} must be a 3-number array")
    coords: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ToolError(f"{label} entries must be numbers")
        val = float(item)
        if min_val is not None and val < min_val or max_val is not None and val > max_val:
            raise ToolError(f"{label} values must be within [{min_val}, {max_val}], got {val}")
        coords.append(val)
    return coords[0], coords[1], coords[2]


def _parse_json_rotation(raw: Any, version: MinecraftRelease, label: str) -> Rotation | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ToolError(f"{label}.rotation must be an object")
    origin = _require_vec3(raw.get("origin"), f"{label}.rotation.origin")
    rescale = raw.get("rescale", False)
    if not isinstance(rescale, bool):
        raise ToolError(f"{label}.rotation.rescale must be a boolean")

    if "axis" in raw or "angle" in raw:
        axis = raw.get("axis")
        angle = raw.get("angle")
        if axis not in ("x", "y", "z") or isinstance(angle, bool) or not isinstance(angle, (int, float)):
            raise ToolError(f"{label}.rotation requires axis ('x'|'y'|'z') and numeric angle")
        angles = (
            float(angle) if axis == "x" else 0.0,
            float(angle) if axis == "y" else 0.0,
            float(angle) if axis == "z" else 0.0,
        )
    else:
        parsed_axes: list[float] = []
        for axis in ("x", "y", "z"):
            val = raw.get(axis, 0.0)
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise ToolError(f"{label}.rotation.{axis} must be a number")
            parsed_axes.append(float(val))
        angles = (parsed_axes[0], parsed_axes[1], parsed_axes[2])

    if not any(angles):
        return None
    version.validate_rotation(angles)
    return Rotation(angles, origin, rescale)


def _extract_texture_entry(raw: Any, key: str) -> tuple[str, bool]:
    if isinstance(raw, str):
        if not raw.strip():
            raise ToolError(f"textures.{key} cannot be empty")
        return raw.strip(), False
    if isinstance(raw, dict):
        sprite = raw.get("sprite")
        if not isinstance(sprite, str) or not sprite.strip():
            raise ToolError(f"textures.{key}.sprite must be a non-empty string")
        force = raw.get("force_translucent", False)
        if not isinstance(force, bool):
            raise ToolError(f"textures.{key}.force_translucent must be a boolean")
        return sprite.strip(), force
    raise ToolError(f"textures.{key} must be a texture ID string, '#variable', or texture object")


@dataclass(frozen=True, slots=True)
class _FaceTexture:
    slot_chain: tuple[str, ...]
    sprite: ParsedBlockId | None
    force_translucent: bool


def _resolve_texture_ref(
    value: str,
    merged_textures: dict[str, tuple[str, bool]],
    label: str,
) -> _FaceTexture:
    if not value.startswith("#"):
        # Literal sprite ID directly on a face; normalize slot name from leaf segment.
        sprite = _parse_resource_ref(value, context=f"{label}.texture")
        slot = sprite.resource_path.rsplit("/", 1)[-1]
        return _FaceTexture((slot,), sprite, False)

    key = value[1:]
    if not key:
        raise ToolError(f"{label}.texture cannot be bare '#'")
    visited: list[str] = []
    force_translucent = False
    while True:
        if key in visited:
            cycle = " -> ".join(f"#{name}" for name in (*visited, key))
            raise ToolError(f"Cyclic texture variable reference in model JSON: {cycle}")
        visited.append(key)
        entry = merged_textures.get(key)
        if entry is None:
            # Unbound variable: keep terminal key as slot name so native slices can still supply it.
            return _FaceTexture(tuple(visited), None, force_translucent)
        target, entry_force = entry
        force_translucent = force_translucent or entry_force
        if target.startswith("#"):
            next_key = target[1:]
            if not next_key:
                raise ToolError(f"textures.{key} cannot point to bare '#'")
            key = next_key
            continue
        sprite = _parse_resource_ref(target, context=f"textures.{key}")
        return _FaceTexture(tuple(visited), sprite, force_translucent)


def _parse_json_uv(raw: Any, label: str) -> UV:
    if not isinstance(raw, list) or len(raw) != 4:
        raise ToolError(f"{label}.uv must be a 4-number [u1, v1, u2, v2] array")
    values: list[float] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ToolError(f"{label}.uv entries must be numbers")
        val = float(item)
        if val < 0 or val > 16:
            raise ToolError(f"{label}.uv values must be within [0, 16], got {val}")
        values.append(val)
    return values[0], values[1], values[2], values[3]


def load_model_json_plan(
    locks: Reservation, model_path: str,
    *,
    minecraft_version: str,
    resource_roots: Sequence[str] | None = None,
    textures: Bindings | None = None,
    front_facing: HorizontalFacing = "north",
    spec_source: ModelSpecSource = "explicit",
) -> ModelPlan:
    """Read a static Java block model JSON with parent inheritance into a unified ModelPlan."""
    if reject_traversal(model_path):
        raise ToolError(f"Path traversal is not allowed in model_path: {model_path!r}")
    resolved_model = Path(locks.source(model_path, anchor=False))
    if resolved_model.suffix.lower() != ".json":
        raise ToolError(f"model_path must point to a .json file: '{resolved_model}'")

    version = resolve_minecraft_version(minecraft_version, feature="model")
    roots = resolve_resource_roots(locks, resolved_model, resource_roots)

    chain_docs: list[tuple[str, dict[str, Any]]] = []
    input_conditions: list[FileCondition] = []
    parent_chain: list[str] = []
    diagnostics: list[TextureDiagnostic] = []
    visited_files: set[str] = set()
    visited_parents: set[str] = set()

    current_path: Path | None = resolved_model
    builtin_elements: list[dict[str, Any]] | None = None
    builtin_textures: dict[str, str] = {}

    while current_path is not None:
        key = os.path.normcase(str(current_path.resolve()))
        if key in visited_files:
            raise ToolError(f"Cyclic parent inheritance detected at '{current_path}'")
        visited_files.add(key)
        condition, doc = _read_model_json_cached(current_path, f"model[{len(chain_docs)}]")
        input_conditions.append(condition)
        chain_docs.append((str(current_path), doc))

        raw_parent = doc.get("parent")
        if raw_parent is None:
            break
        parent = _parse_resource_ref(raw_parent, context=f"{current_path.name}.parent")
        parent_id = parent.full_id
        if parent_id in _NON_STATIC_PARENTS:
            raise ToolError(
                f"Model '{resolved_model.name}' inherits non-static parent '{parent_id}'. "
                "Static block model preview supports cuboid elements only."
            )
        if parent_id in visited_parents:
            raise ToolError(f"Cyclic parent reference in model hierarchy: '{parent_id}'")
        visited_parents.add(parent_id)
        parent_chain.append(parent_id)

        disk_parent = _find_asset_in_roots(locks, roots, parent, "models", ".json")
        if disk_parent is not None:
            current_path = disk_parent
            continue

        if parent_id in _DISPLAY_ONLY_VANILLA_PARENTS:
            diagnostics.append(TextureDiagnostic(
                level="info", code="display_parent_skipped", slot="model",
                message=f"Display-only vanilla parent '{parent_id}' not found on disk; geometry inherited without display transforms.",
            ))
            break

        builtin = _builtin_vanilla_elements(parent)
        if builtin is not None:
            builtin_elements, builtin_textures = builtin
            diagnostics.append(TextureDiagnostic(
                level="info", code="builtin_vanilla_parent", slot="model",
                message=f"Resolved vanilla parent '{parent_id}' using built-in static template geometry.",
            ))
            break

        raise ToolError(
            f"Parent model '{parent_id}' not found in resource_roots {[str(r) for r in roots]}. "
            "Pass resource_roots containing the parent model's assets directory."
        )

    # Merge textures from outermost parent down to child so child bindings override parent bindings.
    merged_textures: dict[str, tuple[str, bool]] = {
        key: (value, False) for key, value in builtin_textures.items()
    }
    raw_elements: list[dict[str, Any]] | None = None
    has_tint = False
    has_display = False
    for _, doc in reversed(chain_docs):
        if "display" in doc:
            has_display = True
        doc_textures = doc.get("textures")
        if doc_textures is not None:
            if not isinstance(doc_textures, dict):
                raise ToolError("Model 'textures' field must be an object")
            for tex_key, tex_val in doc_textures.items():
                if not isinstance(tex_key, str) or not tex_key:
                    raise ToolError("Texture slot keys must be non-empty strings")
                merged_textures[tex_key] = _extract_texture_entry(tex_val, tex_key)

    # Elements follow Minecraft inheritance: nearest model in child->parent order that defines 'elements' wins.
    for _, doc in chain_docs:
        if "elements" in doc:
            candidate_elements = doc["elements"]
            if not isinstance(candidate_elements, list):
                raise ToolError("Model 'elements' field must be an array")
            raw_elements = candidate_elements
            break
    if raw_elements is None:
        raw_elements = builtin_elements
    if not raw_elements:
        raise ToolError(
            f"Model '{resolved_model.name}' defines no static cuboid elements (and none were inherited from parents)."
        )

    compiled_elements: list[ModelElement] = []
    resolved_textures: dict[str, _FaceTexture] = {}
    slot_sprites: dict[str, ParsedBlockId | None] = {}
    owners: dict[ParsedBlockId, str] = {}
    aliases: dict[str, str] = {}

    for index, elem in enumerate(raw_elements):
        label = f"elements[{index}]"
        if not isinstance(elem, dict):
            raise ToolError(f"{label} must be an object")
        start = _require_vec3(elem.get("from"), f"{label}.from", min_val=-16, max_val=32)
        end = _require_vec3(elem.get("to"), f"{label}.to", min_val=-16, max_val=32)
        lengths = [b - a for a, b in zip(start, end, strict=True)]
        if min(lengths) < 0 or lengths.count(0) > 1:
            raise ToolError(f"{label}: require from <= to with at least two positive dimensions")

        shade = elem.get("shade", True)
        if not isinstance(shade, bool):
            raise ToolError(f"{label}.shade must be a boolean")
        rotation = _parse_json_rotation(elem.get("rotation"), version, label)

        raw_faces = elem.get("faces")
        if not isinstance(raw_faces, dict) or not raw_faces:
            continue

        uvs: dict[FaceDirection, UV] = {}
        turns: dict[FaceDirection, int] = {}
        face_meta: dict[FaceDirection, tuple[_FaceTexture, bool, FaceDirection | None]] = {}
        for direction_key, face_obj in raw_faces.items():
            if direction_key not in _VALID_DIRECTIONS:
                raise ToolError(f"{label}.faces contains unknown direction {direction_key!r}")
            if not isinstance(face_obj, dict):
                raise ToolError(f"{label}.faces.{direction_key} must be an object")
            direction: FaceDirection = direction_key  # type: ignore[assignment]
            face_label = f"{label}.faces.{direction}"

            raw_ref = face_obj.get("texture")
            if not isinstance(raw_ref, str) or not raw_ref.strip():
                raise ToolError(f"{face_label}.texture must be a non-empty string")
            ref = raw_ref.strip()
            texture = resolved_textures.get(ref)
            if texture is None:
                texture = _resolve_texture_ref(ref, merged_textures, face_label)
                resolved_textures[ref] = texture

            if "uv" in face_obj and face_obj["uv"] is not None:
                uvs[direction] = _parse_json_uv(face_obj["uv"], face_label)
                auto_uv = False
            else:
                uvs[direction] = projected_uv(start, end, direction)
                auto_uv = True

            face_rot = face_obj.get("rotation", 0)
            if isinstance(face_rot, bool) or face_rot not in _VALID_FACE_ROTATIONS:
                raise ToolError(f"{face_label}.rotation must be 0, 90, 180, or 270")
            turns[direction] = int(face_rot)

            cullface = face_obj.get("cullface")
            if cullface is not None and cullface not in _VALID_DIRECTIONS:
                raise ToolError(f"{face_label}.cullface must be a valid face direction")
            if "tintindex" in face_obj:
                has_tint = True
            face_meta[direction] = (texture, auto_uv, cullface)

        quads = build_element_quads(start, end, uvs, rotation=rotation, uv_rotations=turns, shade=shade)
        if not quads:
            continue
        faces: list[ModelFace] = []
        for quad in quads:
            texture, auto_uv, cullface = face_meta[quad.direction]
            slot = texture.slot_chain[-1]
            if texture.sprite is not None:
                # One resource has one editable slice, even across different face render passes.
                slot = owners.setdefault(texture.sprite, slot)
            for name in texture.slot_chain:
                if slot_sprites.setdefault(name, texture.sprite) != texture.sprite:
                    raise ToolError(f"Slot {name!r} resolves to conflicting textures")
                if name != slot:
                    aliases[name] = slot
            faces.append(ModelFace(
                quad, slot, uvs[quad.direction], turns[quad.direction], cullface, auto_uv, texture.force_translucent,
            ))
        compiled_elements.append(ModelElement(index, start, end, rotation, faces))

    if not compiled_elements:
        raise ToolError(f"Model '{resolved_model.name}' produced no visible non-degenerate faces")

    if has_tint:
        diagnostics.append(TextureDiagnostic(
            level="info", code="tintindex_ignored", slot="model",
            message="Static preview ignores biome/block tintindex coloring and shows untinted texture colors.",
        ))
    if has_display:
        diagnostics.append(TextureDiagnostic(
            level="info", code="display_ignored", slot="model",
            message="Static preview uses orthographic block cameras and ignores model display transforms.",
        ))

    bindings, explicit_slots = resolve_slot_bindings(version, compiled_elements, textures or {}, aliases)
    return ModelPlan(
        version=version,
        preset=None,
        uv_mode="auto_relative",
        elements=compiled_elements,
        bindings=bindings,
        front_facing=front_facing,
        source_kind="model_json",
        spec_source=spec_source,
        model_path=resolved_model,
        parent_chain=tuple(parent_chain),
        pack_textures={
            owner: _find_asset_in_roots(locks, roots, sprite, "textures", ".png") for sprite, owner in owners.items()
        },
        texture_references={owner: sprite.full_id for sprite, owner in owners.items()},
        slot_aliases=aliases,
        explicit_slots=explicit_slots,
        model_diagnostics=tuple(diagnostics),
        inputs=tuple(input_conditions),
    )
