"""Plan and build editable layered Aseprite projects from static Minecraft block models."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
import tempfile

from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image

from ..concurrency import reserve_artifacts
from ..contracts import LayerGroupSpec, Region
from ..editing import compile_canvas_layers, parse_palette_colors
from ..region_read import MAX_REGION_PIXELS, check_region_budget
from ..static_textures import TextureDiagnostic
from .custom_block import (
    Elements, EmbeddedModelSpec, ModelPlan, ModelPreset, SlotUvSummary, build_uv_mappings,
    collect_model_diagnostics, plan_model,
)
from .custom_block_render import render_uv_guide_image
from .geometry import HorizontalFacing, UVMode
from .model_loader import load_model_json_plan
from .model_textures import read_native_model_project_state, static_png
from .version import DEFAULT_MINECRAFT_VERSION


@dataclass(frozen=True, slots=True)
class ModelProjectPlan:
    model_plan: ModelPlan
    embedded_spec: EmbeddedModelSpec
    width: int
    height: int
    slots: dict[str, Region]
    uv_mappings: dict[str, SlotUvSummary]
    diagnostics: list[TextureDiagnostic]
    imported_slots: dict[str, str]
    imported_images: dict[str, Image.Image]
    uv_guide_layer: str | None


@dataclass(frozen=True, slots=True)
class ModelProjectUpdatePlan:
    model_plan: ModelPlan
    embedded_spec: EmbeddedModelSpec
    width: int
    height: int
    slots: dict[str, Region]
    preserved_slots: tuple[str, ...]
    added_slots: dict[str, Region]
    unused_slots: tuple[str, ...]
    removed_slots: tuple[str, ...]
    uv_mappings: dict[str, SlotUvSummary]
    diagnostics: list[TextureDiagnostic]
    imported_slots: dict[str, str]
    imported_images: dict[str, Image.Image]
    uv_guide_layer: str | None
    remove_uv_guide_layer: str | None


def _choose_uv_guide_layer_name(blocked_names: set[str], preferred: str | None = None) -> str:
    if preferred and preferred not in blocked_names:
        return preferred
    for candidate in ("uv_guide", "_uv_guide", "_uv_guide_ref"):
        if candidate not in blocked_names:
            return candidate
    suffix = 1
    while f"_uv_guide_{suffix}" in blocked_names:
        suffix += 1
    return f"_uv_guide_{suffix}"


def _build_embedded_spec(
    plan: ModelPlan,
    *,
    elements: Elements | None,
    resource_roots: Sequence[str] | None,
    texture_size: int,
    uv_guide_layer: str | None,
) -> EmbeddedModelSpec:
    return EmbeddedModelSpec(
        source_kind=plan.source_kind,
        minecraft_version=plan.version.version,
        uv_mode=plan.uv_mode,
        front_facing=plan.front_facing,
        preset=plan.preset if plan.source_kind == "preset" else None,
        elements=list(elements) if plan.source_kind == "elements" and elements is not None else None,
        model_path=str(plan.model_path) if plan.source_kind == "model_json" and plan.model_path is not None else None,
        resource_roots=list(resource_roots) if plan.source_kind == "model_json" and resource_roots else None,
        texture_size=texture_size,
        uv_guide_layer=uv_guide_layer,
    )


def _serialize_embedded_spec(spec: EmbeddedModelSpec) -> str:
    return spec.model_dump_json(by_alias=True, exclude_none=True)


async def plan_model_project(
    *,
    minecraft_version: str,
    preset: ModelPreset | None,
    elements: Elements | None,
    model_path: str | None,
    resource_roots: Sequence[str] | None,
    uv_mode: UVMode,
    front_facing: HorizontalFacing = "north",
    texture_size: int,
    import_existing_textures: bool,
    include_uv_guide: bool,
) -> ModelProjectPlan:
    """Resolve model geometry, slot rectangles, imported pack textures, and UV mappings."""
    if resource_roots is not None and model_path is None:
        raise ToolError("resource_roots requires model_path")

    if model_path is not None:
        plan = await load_model_json_plan(
            model_path,
            minecraft_version=minecraft_version,
            resource_roots=resource_roots,
            front_facing=front_facing,
        )
    else:
        plan = plan_model(minecraft_version, preset, elements, None, uv_mode, front_facing=front_facing)

    imported_slots: dict[str, str] = {}
    imported_images: dict[str, Image.Image] = {}
    if import_existing_textures and plan.source_kind == "model_json":
        existing_paths = [
            path for path in plan.pack_textures.values() if path is not None and path.is_file()
        ]
        if existing_paths:
            await reserve_artifacts(existing_paths, read_only=True)
        for slot in plan.bindings:
            pack_path = plan.pack_textures.get(slot)
            if pack_path is not None and pack_path.is_file():
                imported_images[slot] = static_png(pack_path)
                imported_slots[slot] = str(pack_path)

    slots: dict[str, Region] = {}
    slot_sizes: dict[str, tuple[int, int]] = {}
    cursor_x = 0
    max_height = 0
    for slot in plan.bindings:
        if slot in imported_images:
            slot_w, slot_h = imported_images[slot].size
        else:
            slot_w, slot_h = texture_size, texture_size
        slots[slot] = Region(x=cursor_x, y=0, width=slot_w, height=slot_h)
        slot_sizes[slot] = (slot_w, slot_h)
        cursor_x += slot_w
        max_height = max(max_height, slot_h)

    check_region_budget(Region(width=cursor_x, height=max_height), MAX_REGION_PIXELS)
    uv_mappings = build_uv_mappings(plan.elements, slot_sizes)
    guide_name = _choose_uv_guide_layer_name(set(slots)) if include_uv_guide else None
    embedded_spec = _build_embedded_spec(
        plan,
        elements=elements,
        resource_roots=resource_roots,
        texture_size=texture_size,
        uv_guide_layer=guide_name,
    )

    return ModelProjectPlan(
        model_plan=plan,
        embedded_spec=embedded_spec,
        width=cursor_x,
        height=max_height,
        slots=slots,
        uv_mappings=uv_mappings,
        diagnostics=collect_model_diagnostics(plan, uv_mappings),
        imported_slots=imported_slots,
        imported_images=imported_images,
        uv_guide_layer=guide_name,
    )


async def plan_model_project_update(
    filename: str,
    *,
    minecraft_version: str | None,
    preset: ModelPreset | None,
    elements: Elements | None,
    model_path: str | None,
    resource_roots: Sequence[str] | None,
    uv_mode: UVMode | None,
    front_facing: HorizontalFacing | None,
    texture_size: int | None,
    import_existing_textures: bool,
    include_uv_guide: bool | None,
    remove_unused_slots: bool,
) -> ModelProjectUpdatePlan:
    """Plan a non-destructive geometry/UV/slot update while preserving all painted slot artwork."""
    state = await read_native_model_project_state(filename)
    if state.frames != 1:
        raise ToolError("update_minecraft_model requires a single-frame project")
    if state.color_mode != "rgb":
        raise ToolError("update_minecraft_model requires an RGB project")

    existing_spec = state.parsed_spec()
    has_explicit_shape = preset is not None or elements is not None or model_path is not None
    if not has_explicit_shape and existing_spec is None:
        raise ToolError(
            "This project has no embedded Minecraft model spec. "
            "Pass preset, elements, or model_path to attach a model spec and update the project."
        )

    effective_version = minecraft_version or (existing_spec.minecraft_version if existing_spec else DEFAULT_MINECRAFT_VERSION)
    effective_uv_mode = uv_mode or (existing_spec.uv_mode if existing_spec else "auto_relative")
    effective_facing: HorizontalFacing = front_facing or (existing_spec.front_facing if existing_spec else "north")
    effective_texture_size = texture_size or (existing_spec.texture_size if existing_spec else 16)
    effective_include_guide = (
        include_uv_guide
        if include_uv_guide is not None
        else (existing_spec.uv_guide_layer is not None if existing_spec is not None else True)
    )

    if has_explicit_shape:
        if resource_roots is not None and model_path is None:
            raise ToolError("resource_roots requires model_path")
        effective_preset = preset
        effective_elements = elements
        effective_model_path = model_path
        effective_roots = resource_roots
    else:
        assert existing_spec is not None
        if resource_roots is not None and existing_spec.source_kind != "model_json":
            raise ToolError("resource_roots requires model_path")
        effective_preset = existing_spec.preset
        effective_elements = existing_spec.elements
        effective_model_path = existing_spec.model_path
        effective_roots = resource_roots if resource_roots is not None else existing_spec.resource_roots

    if effective_model_path is not None:
        plan = await load_model_json_plan(
            effective_model_path,
            minecraft_version=effective_version,
            resource_roots=effective_roots,
            front_facing=effective_facing,
            spec_source="embedded",
        )
    else:
        plan = plan_model(
            effective_version,
            effective_preset,
            effective_elements,
            None,
            effective_uv_mode,
            front_facing=effective_facing,
            spec_source="embedded",
        )

    existing_slices: dict[str, Region] = {}
    for entry in state.slices:
        if entry.name in existing_slices:
            raise ToolError(f"Ambiguous duplicate slice in project: '{entry.name}'")
        existing_slices[entry.name] = entry.to_region()

    imported_slots: dict[str, str] = {}
    imported_images: dict[str, Image.Image] = {}
    if import_existing_textures and plan.source_kind == "model_json":
        missing_paths = [
            plan.pack_textures[slot]
            for slot in plan.bindings
            if slot not in existing_slices and plan.pack_textures.get(slot) is not None
        ]
        existing_pack_files = [path for path in missing_paths if path is not None and path.is_file()]
        if existing_pack_files:
            await reserve_artifacts(existing_pack_files, read_only=True)
        for slot in plan.bindings:
            if slot in existing_slices:
                continue
            pack_path = plan.pack_textures.get(slot)
            if pack_path is not None and pack_path.is_file():
                imported_images[slot] = static_png(pack_path)
                imported_slots[slot] = str(pack_path)

    slots: dict[str, Region] = {}
    slot_sizes: dict[str, tuple[int, int]] = {}
    preserved: list[str] = []
    added: dict[str, Region] = {}
    cursor_x = state.width
    max_height = state.height

    for slot in plan.bindings:
        if slot in existing_slices:
            rect = existing_slices[slot]
            preserved.append(slot)
            slots[slot] = rect
            slot_sizes[slot] = (rect.width, rect.height)
            continue
        if slot in imported_images:
            slot_w, slot_h = imported_images[slot].size
        else:
            slot_w, slot_h = effective_texture_size, effective_texture_size
        rect = Region(x=cursor_x, y=0, width=slot_w, height=slot_h)
        added[slot] = rect
        slots[slot] = rect
        slot_sizes[slot] = (slot_w, slot_h)
        cursor_x += slot_w
        max_height = max(max_height, slot_h)

    unused = tuple(name for name in existing_slices if name not in plan.bindings)
    removed = unused if remove_unused_slots else ()

    check_region_budget(Region(width=cursor_x, height=max_height), MAX_REGION_PIXELS)
    uv_mappings = build_uv_mappings(plan.elements, slot_sizes)
    diagnostics = collect_model_diagnostics(plan, uv_mappings)
    if unused and not remove_unused_slots:
        diagnostics.append(TextureDiagnostic(
            level="info",
            code="unused_slots_preserved",
            slot="model",
            message=(
                f"Preserved {len(unused)} unused slice(s) not referenced by the updated geometry: "
                f"{', '.join(unused)}. Pass remove_unused_slots=true to delete them."
            ),
        ))

    prior_guide = existing_spec.uv_guide_layer if existing_spec is not None else None
    blocked_guide_names = set(slots) | set(existing_slices) | {
        layer.name for layer in state.top_layers
        if not layer.is_image or (prior_guide is None or layer.name != prior_guide)
    }
    guide_name = (
        _choose_uv_guide_layer_name(blocked_guide_names, preferred=prior_guide)
        if effective_include_guide
        else None
    )
    remove_guide = prior_guide if not effective_include_guide and prior_guide else None

    embedded_spec = _build_embedded_spec(
        plan,
        elements=effective_elements,
        resource_roots=effective_roots,
        texture_size=effective_texture_size,
        uv_guide_layer=guide_name,
    )

    return ModelProjectUpdatePlan(
        model_plan=plan,
        embedded_spec=embedded_spec,
        width=cursor_x,
        height=max_height,
        slots=slots,
        preserved_slots=tuple(preserved),
        added_slots=added,
        unused_slots=unused,
        removed_slots=removed,
        uv_mappings=uv_mappings,
        diagnostics=diagnostics,
        imported_slots=imported_slots,
        imported_images=imported_images,
        uv_guide_layer=guide_name,
        remove_uv_guide_layer=remove_guide,
    )


def _render_full_uv_guide(
    width: int, height: int, slots: dict[str, Region], uv_mappings: dict[str, SlotUvSummary], staging_dir: Path,
) -> Path:
    guide_canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    for slot, rect in slots.items():
        slot_guide = render_uv_guide_image(
            rect.width, rect.height, uv_mappings[slot].faces or (), scale=1,
        )
        guide_canvas.alpha_composite(slot_guide, (rect.x, rect.y))
    guide_png = staging_dir / "uv-guide.png"
    guide_canvas.save(guide_png)
    return guide_png


def build_model_canvas_request(
    project_plan: ModelProjectPlan,
    staging_dir: Path,
    *,
    palette: list[str] | None,
) -> dict[str, object]:
    """Assemble the atomic Lua create_canvas payload with optional staged PNGs, UV guide, and embedded spec."""
    groups = [
        LayerGroupSpec(name=slot, layers=["base", "shade", "highlight", "accents"])
        for slot in project_plan.slots
    ]
    stamps: list[dict[str, object]] = []
    for index, (slot, image) in enumerate(project_plan.imported_images.items(), start=1):
        staged = staging_dir / f"import-{index}.png"
        image.save(staged)
        rect = project_plan.slots[slot]
        stamps.append({
            "layer_path": [slot, "base"],
            "image_path": str(staged),
            "x": rect.x,
            "y": rect.y,
        })

    overlay_layers: list[str] = []
    hidden_layers: list[list[str]] = []
    if project_plan.uv_guide_layer is not None:
        overlay_layers.append(project_plan.uv_guide_layer)
        hidden_layers.append([project_plan.uv_guide_layer])
        guide_png = _render_full_uv_guide(
            project_plan.width, project_plan.height, project_plan.slots, project_plan.uv_mappings, staging_dir,
        )
        stamps.append({
            "layer_path": [project_plan.uv_guide_layer],
            "image_path": str(guide_png),
            "x": 0,
            "y": 0,
        })

    return {
        "width": project_plan.width,
        "height": project_plan.height,
        **compile_canvas_layers(None, groups),
        "overlay_layers": overlay_layers,
        "hidden_layers": hidden_layers,
        "stamps": stamps,
        "slots": {name: region.model_dump() for name, region in project_plan.slots.items()},
        "palette": parse_palette_colors(palette) if palette else None,
        "model_spec": _serialize_embedded_spec(project_plan.embedded_spec),
    }


def build_model_update_request(
    update_plan: ModelProjectUpdatePlan,
    staging_dir: Path,
) -> dict[str, object]:
    """Assemble the atomic Lua update_model_project payload preserving all painted slot artwork."""
    added_payload = [
        {
            "name": slot,
            "region": rect.model_dump(),
            "group": {"name": slot, "layers": ["base", "shade", "highlight", "accents"]},
        }
        for slot, rect in update_plan.added_slots.items()
    ]
    stamps: list[dict[str, object]] = []
    for index, (slot, image) in enumerate(update_plan.imported_images.items(), start=1):
        staged = staging_dir / f"import-{index}.png"
        image.save(staged)
        rect = update_plan.added_slots[slot]
        stamps.append({
            "layer_path": [slot, "base"],
            "image_path": str(staged),
            "x": rect.x,
            "y": rect.y,
        })

    uv_guide_payload: dict[str, str] | None = None
    if update_plan.uv_guide_layer is not None:
        guide_png = _render_full_uv_guide(
            update_plan.width, update_plan.height, update_plan.slots, update_plan.uv_mappings, staging_dir,
        )
        uv_guide_payload = {
            "layer_name": update_plan.uv_guide_layer,
            "image_path": str(guide_png),
        }

    return {
        "width": update_plan.width,
        "height": update_plan.height,
        "preserved_slots": list(update_plan.preserved_slots),
        "added_slots": added_payload,
        "remove_slots": list(update_plan.removed_slots),
        "stamps": stamps,
        "uv_guide": uv_guide_payload,
        "remove_uv_guide_layer": update_plan.remove_uv_guide_layer,
        "model_spec": _serialize_embedded_spec(update_plan.embedded_spec),
    }


def staged_model_canvas_dir() -> tempfile.TemporaryDirectory[str]:
    return tempfile.TemporaryDirectory(prefix="aseprite-model-init-")
