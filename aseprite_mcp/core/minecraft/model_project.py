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
    Elements, ModelPlan, ModelPreset, SlotUvSummary, build_uv_mappings, collect_model_diagnostics, plan_model,
)
from .custom_block_render import render_uv_guide_image
from .geometry import UVMode
from .model_loader import load_model_json_plan
from .model_textures import static_png


@dataclass(frozen=True, slots=True)
class ModelProjectPlan:
    model_plan: ModelPlan
    width: int
    height: int
    slots: dict[str, Region]
    uv_mappings: dict[str, SlotUvSummary]
    diagnostics: list[TextureDiagnostic]
    imported_slots: dict[str, str]
    imported_images: dict[str, Image.Image]
    uv_guide_layer: str | None


def _choose_uv_guide_layer_name(slot_names: set[str]) -> str:
    for candidate in ("uv_guide", "_uv_guide", "_uv_guide_ref"):
        if candidate not in slot_names:
            return candidate
    suffix = 1
    while f"_uv_guide_{suffix}" in slot_names:
        suffix += 1
    return f"_uv_guide_{suffix}"


async def plan_model_project(
    *,
    minecraft_version: str,
    preset: ModelPreset | None,
    elements: Elements | None,
    model_path: str | None,
    resource_roots: Sequence[str] | None,
    uv_mode: UVMode,
    texture_size: int,
    import_existing_textures: bool,
    include_uv_guide: bool,
) -> ModelProjectPlan:
    """Resolve model geometry, slot rectangles, imported pack textures, and UV mappings."""
    if resource_roots is not None and model_path is None:
        raise ToolError("resource_roots requires model_path")

    if model_path is not None:
        plan = await load_model_json_plan(
            model_path, minecraft_version=minecraft_version, resource_roots=resource_roots,
        )
    else:
        plan = plan_model(minecraft_version, preset, elements, None, uv_mode)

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

    return ModelProjectPlan(
        model_plan=plan,
        width=cursor_x,
        height=max_height,
        slots=slots,
        uv_mappings=uv_mappings,
        diagnostics=collect_model_diagnostics(plan, uv_mappings),
        imported_slots=imported_slots,
        imported_images=imported_images,
        uv_guide_layer=guide_name,
    )


def build_model_canvas_request(
    project_plan: ModelProjectPlan,
    staging_dir: Path,
    *,
    palette: list[str] | None,
) -> dict[str, object]:
    """Assemble the atomic Lua create_canvas payload with optional staged PNGs and UV guide."""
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
        guide_canvas = Image.new("RGBA", (project_plan.width, project_plan.height), (0, 0, 0, 0))
        for slot, rect in project_plan.slots.items():
            slot_guide = render_uv_guide_image(
                rect.width, rect.height, project_plan.uv_mappings[slot].faces, scale=1,
            )
            guide_canvas.alpha_composite(slot_guide, (rect.x, rect.y))
        guide_png = staging_dir / "uv-guide.png"
        guide_canvas.save(guide_png)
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
    }


def staged_model_canvas_dir() -> tempfile.TemporaryDirectory[str]:
    return tempfile.TemporaryDirectory(prefix="aseprite-model-init-")
