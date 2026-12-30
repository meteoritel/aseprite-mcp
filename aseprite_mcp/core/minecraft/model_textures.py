"""Sample model slots from native projects or pack PNGs and classify Alpha and UVs."""

from collections import Counter, OrderedDict
from dataclasses import dataclass
import io
from pathlib import Path
import tempfile
from typing import Literal

from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image

from ..contracts import ContractModel, Region
from ..editing import NATIVE_EXTENSIONS
from ..file_publication import FileCondition, read_file
from ..operations import run_operation
from ..pixel_metrics import AlphaCounts, PixelGrid, alpha_counts
from ..region_read import MAX_REGION_PIXELS, check_region_budget
from ..state import NO_ACTIVE_FILE_ERROR
from ..static_textures import TextureDiagnostic
from .custom_block import (
    Bindings, ModelPlan, ModelPreset, ModelSpecSource, RenderLayer, SlotUvSummary,
    build_uv_mappings, collect_model_diagnostics,
)
from .geometry import FaceDirection, HorizontalFacing, UVMode
from .model_spec import ResolvedModel

SlotSourceKind = Literal["native", "png", "pack"]

_MAX_PNG_CACHE_ENTRIES = 64
_PNG_CACHE: OrderedDict[bytes, tuple[int, int, bytes]] = OrderedDict()


class Sample(ContractModel):
    name: str
    found: bool = True
    slice_name: str | None = None
    region: Region | None = None


class ModelSlot(ContractModel):
    source: SlotSourceKind = "native"
    slice_name: str | None
    group: str | None
    texture_file: str | None = None
    region: Region
    alpha: AlphaCounts
    detected_render_layer: RenderLayer
    render_layer: RenderLayer


class GeometrySummary(ContractModel):
    elements: int
    faces: int
    auto_uv_faces: int
    cullfaces: dict[FaceDirection, int]


class ModelReport(ContractModel):
    filename: str
    source_kind: Literal["native", "png", "pack"]
    spec_source: ModelSpecSource = "explicit"
    model_path: str | None = None
    parent_chain: list[str] = []
    minecraft_version: str
    resource_pack_format: int
    resource_pack_minor: int
    preset: ModelPreset | None
    uv_mode: UVMode
    front_facing: HorizontalFacing = "north"
    geometry: GeometrySummary
    slots: dict[str, ModelSlot]
    slot_aliases: dict[str, str]
    texture_references: dict[str, str]
    uv_mappings: dict[str, SlotUvSummary]
    detected_render_layer: RenderLayer
    render_layer: RenderLayer
    diagnostics: list[TextureDiagnostic]

    def settings(self) -> str:
        if self.model_path is not None:
            shape = f"model={Path(self.model_path).name}"
        else:
            shape = f"preset={self.preset}" if self.preset else f"elements={self.geometry.elements}"
        sources = {slot.source for slot in self.slots.values()}
        if sources == {"pack"}:
            sampling = "pack PNGs"
        elif sources == {"png"}:
            sampling = "external PNGs" if len(self.slots) > 1 else "PNG"
        elif sources == {"png", "pack"}:
            sampling = "hybrid PNG+pack"
        elif "native" in sources and sources - {"native"}:
            sampling = "hybrid native+PNG" if "pack" not in sources else "hybrid native+pack"
        elif any(slot.group for slot in self.slots.values()):
            sampling = "group selection"
        elif len(self.slots) == 1:
            name = next(iter(self.slots.values())).slice_name
            sampling = f"slice {name}" if name else "canvas"
        else:
            sampling = "slices"
        warning_count = sum(1 for item in self.diagnostics if item.level == "warning")
        info_count = len(self.diagnostics) - warning_count
        diag_parts = []
        if warning_count:
            diag_parts.append(f"{warning_count} warning(s)")
        if info_count:
            diag_parts.append(f"{info_count} info")
        diag_suffix = f", {', '.join(diag_parts)}" if diag_parts else ""
        return (
            f"Java {self.minecraft_version}, {shape}, UV={self.uv_mode}, front={self.front_facing}, "
            f"{sampling}, layer={self.render_layer}{diag_suffix}"
        )


@dataclass(frozen=True, slots=True)
class ModelSource:
    report: ModelReport
    images: dict[str, Image.Image]
    inputs: tuple[FileCondition, ...] = ()


def read_static_png(filename: str | Path, role: str) -> tuple[FileCondition, Image.Image]:
    """Read a single-frame static PNG from the same bytes that identify its version."""
    path = Path(filename)
    condition, content = read_file(path, role)
    digest = condition.version.digest
    cached = _PNG_CACHE.get(digest)
    if cached is not None:
        _PNG_CACHE.move_to_end(digest)
        width, height, raw = cached
        return condition, Image.frombytes("RGBA", (width, height), raw)
    try:
        with Image.open(io.BytesIO(content)) as loaded:
            if loaded.format != "PNG" or loaded.n_frames != 1:
                raise ToolError(f"Expected a single-frame static PNG: '{path}'")
            check_region_budget(Region(width=loaded.width, height=loaded.height), MAX_REGION_PIXELS)
            rgba = loaded.convert("RGBA")
            raw = rgba.tobytes()
    except (OSError, Image.DecompressionBombError) as exc:
        raise ToolError(f"Cannot read static PNG '{path}': {exc}") from exc
    _PNG_CACHE[digest] = (rgba.width, rgba.height, raw)
    while len(_PNG_CACHE) > _MAX_PNG_CACHE_ENTRIES:
        _PNG_CACHE.popitem(last=False)
    return condition, rgba


async def _native_samples(
    filename: str, bindings: Bindings, *, optional_slots: frozenset[str] = frozenset(),
) -> tuple[list[Sample], dict[str, Image.Image]]:
    requests = [
        {
            "name": name,
            **binding.model_dump(include={"slice_name", "group"}, exclude_none=True),
            **({"optional": True} if name in optional_slots else {}),
        }
        for name, binding in bindings.items()
    ]
    with tempfile.TemporaryDirectory(prefix="aseprite-model-") as directory:
        samples = await run_operation(
            "snapshot_slices", {"slots": requests, "directory": directory, "max_pixels": MAX_REGION_PIXELS},
            list[Sample], filename=filename,
        )
        if [sample.name for sample in samples] != list(bindings):
            raise ToolError("Aseprite returned unexpected texture slots")
        images: dict[str, Image.Image] = {}
        for index, sample in enumerate(samples, start=1):
            if not sample.found:
                continue
            if sample.region is None:
                raise ToolError(f"Missing sampled region for {sample.name}")
            with Image.open(Path(directory) / f"{index}.png") as image:
                if image.size != (sample.region.width, sample.region.height):
                    raise ToolError(f"Invalid snapshot dimensions for {sample.name}")
                images[sample.name] = image.convert("RGBA")
    return samples, images


def _classify(alpha: AlphaCounts) -> RenderLayer:
    if alpha.semi_transparent:
        return "translucent"
    return "cutout" if alpha.transparent else "solid"


def _missing_pack_error(plan: ModelPlan, slot: str) -> ToolError:
    ref = plan.texture_references.get(slot)
    detail = f" ({ref})" if ref else ""
    return ToolError(
        f"Missing texture PNG for slot '{slot}'{detail}. "
        "Pass resource_roots containing its assets directory, or supply a native .aseprite project with a matching slice."
    )


def _load_pack_slot(plan: ModelPlan, slot: str) -> tuple[Image.Image, Path, FileCondition]:
    pack_path = plan.pack_textures.get(slot)
    if pack_path is None or not pack_path.is_file():
        raise _missing_pack_error(plan, slot)
    condition, image = read_static_png(pack_path, f"pack_texture[{slot}]")
    return image, pack_path, condition


async def load_model(resolved: ResolvedModel) -> ModelSource:
    filename = resolved.filename
    plan = resolved.plan
    is_json_model = plan.source_kind == "model_json"

    slot_images: dict[str, Image.Image] = {}
    slot_meta: dict[str, tuple[SlotSourceKind, str | None, Region, str | None]] = {}
    inputs = list(resolved.inputs)

    explicit_png_paths = resolved.png_paths
    for name, png_file in explicit_png_paths.items():
        condition, image = read_static_png(png_file, f"textures[{name}].png_path")
        inputs.append(condition)
        slot_images[name] = image
        slot_meta[name] = ("png", None, Region(width=image.width, height=image.height), str(png_file))

    remaining = {name: binding for name, binding in plan.bindings.items() if name not in slot_images}
    remaining_names = set(remaining)

    if not remaining:
        source_kind: Literal["native", "png", "pack"] = "png"
        if is_json_model:
            assert plan.model_path is not None
            source = str(plan.model_path)
        else:
            source = str(next(iter(explicit_png_paths.values())))
    elif is_json_model and filename is None:
        assert plan.model_path is not None
        source = str(plan.model_path)
        source_kind = "png" if explicit_png_paths else "pack"
        for name in remaining:
            image, pack_path, condition = _load_pack_slot(plan, name)
            inputs.append(condition)
            slot_images[name] = image
            slot_meta[name] = ("pack", None, Region(width=image.width, height=image.height), str(pack_path))
    else:
        if filename is None:
            raise ToolError(NO_ACTIVE_FILE_ERROR)
        source = filename
        suffix = Path(source).suffix.lower()
        if suffix == ".png":
            source_kind = "png"
            explicit_remaining = plan.explicit_slots & remaining_names
            if len(remaining) == 1:
                target_slot = next(iter(remaining))
            elif is_json_model and len(explicit_remaining) == 1:
                target_slot = next(iter(explicit_remaining))
            else:
                raise ToolError(
                    "A single PNG supplies one slot. Use .aseprite for multi-slot slices/groups, "
                    "bind textures.<slot>.png_path per slot, or bind one explicit slot when overriding a model_path."
                )
            binding = remaining[target_slot]
            if binding.slice_name or binding.group:
                raise ToolError("A PNG cannot select slices or groups. Use an .aseprite project.")
            condition, image = read_static_png(source, "filename")
            inputs.append(condition)
            slot_images[target_slot] = image
            slot_meta[target_slot] = ("png", None, Region(width=image.width, height=image.height), source)
            for name in remaining:
                if name == target_slot:
                    continue
                pack_img, pack_path, condition = _load_pack_slot(plan, name)
                inputs.append(condition)
                slot_images[name] = pack_img
                slot_meta[name] = ("pack", None, Region(width=pack_img.width, height=pack_img.height), str(pack_path))
        elif suffix in NATIVE_EXTENSIONS:
            source_kind = "native"
            optional = frozenset(
                name for name in remaining
                if is_json_model
                and name not in plan.explicit_slots
                and plan.pack_textures.get(name) is not None
            )
            samples, native_imgs = await _native_samples(source, remaining, optional_slots=optional)
            if is_json_model and not native_imgs and not explicit_png_paths:
                expected = ", ".join(remaining)
                raise ToolError(
                    f"No matching slices found in '{source}' for model slots [{expected}]. "
                    "Add matching slices, bind textures, or omit filename to preview pack PNGs directly."
                )
            for sample in samples:
                name = sample.name
                pack_target = plan.pack_textures.get(name)
                if sample.found:
                    assert sample.region is not None
                    slot_images[name] = native_imgs[name]
                    slot_meta[name] = (
                        "native", sample.slice_name, sample.region,
                        str(pack_target) if pack_target is not None else None,
                    )
                else:
                    pack_img, pack_path, condition = _load_pack_slot(plan, name)
                    inputs.append(condition)
                    slot_images[name] = pack_img
                    slot_meta[name] = (
                        "pack", None, Region(width=pack_img.width, height=pack_img.height), str(pack_path),
                    )
        else:
            raise ToolError("Use a single-frame .aseprite/.ase project or a static .png")

    faces = [face for element in plan.elements for face in element.faces]
    forced_slots = {face.slot for face in faces if plan.forces_translucency(face)}
    slots: dict[str, ModelSlot] = {}
    diagnostics: list[TextureDiagnostic] = []
    for name, binding in plan.bindings.items():
        slot_source, slice_name, region, texture_file = slot_meta[name]
        image = slot_images[name]
        alpha = alpha_counts(PixelGrid(region, image.tobytes()), limit=12)
        detected = _classify(alpha)
        if binding.render_layer and binding.render_layer != detected:
            diagnostics.append(TextureDiagnostic(
                level="warning", code="render_layer_mismatch", slot=name, samples=alpha.samples,
                message=f"Expected {binding.render_layer}, detected {detected}. Check pixels or omit render_layer.",
            ))
        slots[name] = ModelSlot(
            source=slot_source,
            slice_name=slice_name,
            group=binding.group if slot_source == "native" else None,
            texture_file=texture_file,
            region=region,
            alpha=alpha,
            detected_render_layer=detected,
            render_layer="translucent" if name in forced_slots else detected,
        )

    uv_mappings = build_uv_mappings(
        plan.elements,
        {name: (image.width, image.height) for name, image in slot_images.items()},
    )
    diagnostics.extend(collect_model_diagnostics(plan, uv_mappings))
    diagnostics.sort(key=lambda item: 0 if item.level == "warning" else 1)
    geometry = GeometrySummary(
        elements=len(plan.elements), faces=len(faces), auto_uv_faces=sum(face.auto_uv for face in faces),
        cullfaces=dict(Counter(face.cullface for face in faces if face.cullface)),
    )
    layers = ("solid", "cutout", "translucent")
    report = ModelReport(
        filename=source,
        source_kind=source_kind,
        spec_source=plan.spec_source,
        model_path=str(plan.model_path) if plan.model_path is not None else None,
        parent_chain=list(plan.parent_chain),
        minecraft_version=plan.version.version,
        resource_pack_format=plan.version.resource_pack_format,
        resource_pack_minor=plan.version.resource_pack_minor,
        preset=plan.preset,
        uv_mode=plan.uv_mode,
        front_facing=plan.front_facing,
        geometry=geometry,
        slots=slots,
        slot_aliases=plan.slot_aliases,
        texture_references=plan.texture_references,
        uv_mappings=uv_mappings,
        diagnostics=diagnostics,
        detected_render_layer=max((slot.detected_render_layer for slot in slots.values()), key=layers.index),
        render_layer=max((slot.render_layer for slot in slots.values()), key=layers.index),
    )
    return ModelSource(report, slot_images, tuple(inputs))
