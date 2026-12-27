"""Sample model slots from native projects or pack PNGs and classify Alpha and UVs."""

from collections import Counter, OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
import os
from pathlib import Path
import tempfile
from typing import Literal

from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image

from ..concurrency import reserve_artifacts
from ..contracts import ContractModel, Region
from ..editing import NATIVE_EXTENSIONS
from ..operations import run_operation
from ..pixel_metrics import AlphaCounts, PixelGrid, alpha_counts
from ..region_read import MAX_REGION_PIXELS, check_region_budget
from ..state import prepare_filename, resolve_filename
from ..static_textures import TextureDiagnostic
from .custom_block import (
    Bindings, Elements, EmbeddedModelSpec, ModelPlan, ModelPreset, ModelSpecSource, RenderLayer, SlotUvSummary,
    build_uv_mappings, collect_model_diagnostics, parse_embedded_model_spec, plan_model,
)
from .geometry import FaceDirection, HorizontalFacing, UVMode
from .model_loader import load_model_json_plan
from .version import DEFAULT_MINECRAFT_VERSION

SlotSourceKind = Literal["native", "png", "pack"]

_MAX_PNG_CACHE_ENTRIES = 64
_PNG_CACHE: OrderedDict[tuple[str, int, int], tuple[int, int, bytes]] = OrderedDict()


class NativeSliceBounds(ContractModel):
    name: str
    x: int
    y: int
    width: int
    height: int

    def to_region(self) -> Region:
        return Region(x=self.x, y=self.y, width=self.width, height=self.height)


class NativeTopLayer(ContractModel):
    name: str
    is_group: bool
    is_image: bool


class NativeProjectState(ContractModel):
    width: int
    height: int
    frames: int
    color_mode: Literal["rgb", "other"]
    slices: list[NativeSliceBounds]
    top_layers: list[NativeTopLayer]
    model_spec: str | None = None

    def parsed_spec(self) -> EmbeddedModelSpec | None:
        if self.model_spec is None:
            return None
        return parse_embedded_model_spec(self.model_spec)


async def read_native_model_project_state(filename: str) -> NativeProjectState:
    """Read canvas layout, slices, top-level layers, and any embedded model spec from a native project."""
    return await run_operation("read_model_spec", {}, NativeProjectState, filename=filename)


def _all_explicit_png_bindings(textures: Bindings | None) -> bool:
    return bool(textures) and all(binding.png_path is not None for binding in textures.values())


async def resolve_model_plan(
    *,
    filename: str,
    preset: ModelPreset | None,
    elements: Elements | None,
    model_path: str | None,
    resource_roots: Sequence[str] | None,
    textures: Bindings | None,
    uv_mode: UVMode | None,
    minecraft_version: str | None,
    front_facing: HorizontalFacing | None,
) -> ModelPlan:
    """Resolve model geometry from explicit arguments or from an embedded native project spec."""
    has_explicit_shape = preset is not None or elements is not None or model_path is not None
    if has_explicit_shape:
        if resource_roots is not None and model_path is None:
            raise ToolError("resource_roots requires model_path")
        version = minecraft_version or DEFAULT_MINECRAFT_VERSION
        facing: HorizontalFacing = front_facing or "north"
        if model_path is not None:
            return await load_model_json_plan(
                model_path,
                minecraft_version=version,
                resource_roots=resource_roots,
                textures=textures,
                front_facing=facing,
                spec_source="explicit",
            )
        return plan_model(
            version,
            preset,
            elements,
            textures,
            uv_mode or "auto_relative",
            front_facing=facing,
            spec_source="explicit",
        )

    embedded: EmbeddedModelSpec | None = None
    if not _all_explicit_png_bindings(textures):
        raw_source = resolve_filename(filename)
        if raw_source and Path(raw_source).suffix.lower() in NATIVE_EXTENSIONS:
            source_path = prepare_filename(filename, anchor=False)
            if not filename:
                await reserve_artifacts([Path(source_path)], read_only=True)
            state = await read_native_model_project_state(source_path)
            embedded = state.parsed_spec()

    if embedded is not None:
        version = minecraft_version or embedded.minecraft_version
        facing = front_facing or embedded.front_facing
        if embedded.source_kind == "model_json":
            assert embedded.model_path is not None
            return await load_model_json_plan(
                embedded.model_path,
                minecraft_version=version,
                resource_roots=resource_roots if resource_roots is not None else embedded.resource_roots,
                textures=textures,
                front_facing=facing,
                spec_source="embedded",
            )
        if resource_roots is not None:
            raise ToolError("resource_roots requires model_path")
        return plan_model(
            version,
            embedded.preset,
            embedded.elements,
            textures,
            uv_mode or embedded.uv_mode,
            front_facing=facing,
            spec_source="embedded",
        )

    if resource_roots is not None:
        raise ToolError("resource_roots requires model_path")
    return plan_model(
        minecraft_version or DEFAULT_MINECRAFT_VERSION,
        None,
        None,
        textures,
        uv_mode or "auto_relative",
        front_facing=front_facing or "north",
        spec_source="explicit",
    )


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


def static_png(filename: str | Path) -> Image.Image:
    """Read a single-frame static PNG (square or rectangular atlas) within pixel budget."""
    path = Path(filename).resolve()
    try:
        stat = path.stat()
    except OSError as exc:
        raise ToolError(f"Cannot read static PNG '{path}': {exc}") from exc
    key = (os.path.normcase(str(path)), stat.st_mtime_ns, stat.st_size)
    cached = _PNG_CACHE.get(key)
    if cached is not None:
        _PNG_CACHE.move_to_end(key)
        width, height, raw = cached
        return Image.frombytes("RGBA", (width, height), raw)
    try:
        with Image.open(path) as loaded:
            if loaded.format != "PNG" or loaded.n_frames != 1:
                raise ToolError(f"Expected a single-frame static PNG: '{path}'")
            check_region_budget(Region(width=loaded.width, height=loaded.height), MAX_REGION_PIXELS)
            rgba = loaded.convert("RGBA")
            raw = rgba.tobytes()
    except (OSError, Image.DecompressionBombError) as exc:
        raise ToolError(f"Cannot read static PNG '{path}': {exc}") from exc
    _PNG_CACHE[key] = (rgba.width, rgba.height, raw)
    while len(_PNG_CACHE) > _MAX_PNG_CACHE_ENTRIES:
        _PNG_CACHE.popitem(last=False)
    return rgba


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


async def _load_pack_slot(plan: ModelPlan, slot: str) -> tuple[Image.Image, Path]:
    pack_path = plan.pack_textures.get(slot)
    if pack_path is None or not pack_path.is_file():
        raise _missing_pack_error(plan, slot)
    await reserve_artifacts([pack_path], read_only=True)
    return static_png(pack_path), pack_path


def _has_native_binding(plan: ModelPlan, slot_names: set[str] | frozenset[str] | None = None) -> bool:
    candidates = plan.explicit_slots if slot_names is None else (plan.explicit_slots & slot_names)
    return any(
        plan.bindings[name].slice_name is not None or plan.bindings[name].group is not None
        for name in candidates
    )


async def load_model(filename: str, plan: ModelPlan) -> ModelSource:
    is_json_model = plan.source_kind == "model_json"

    slot_images: dict[str, Image.Image] = {}
    slot_meta: dict[str, tuple[SlotSourceKind, str | None, Region, str | None]] = {}

    explicit_png_paths: dict[str, Path] = {}
    for name, binding in plan.bindings.items():
        if binding.png_path is None:
            continue
        resolved = Path(prepare_filename(binding.png_path, must_exist=True, anchor=False))
        if resolved.suffix.lower() != ".png":
            raise ToolError(f"textures.{name}.png_path must point to a .png file: '{resolved}'")
        explicit_png_paths[name] = resolved
    if explicit_png_paths:
        await reserve_artifacts(list(explicit_png_paths.values()), read_only=True)
    for name, png_file in explicit_png_paths.items():
        image = static_png(png_file)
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
    elif is_json_model and not filename and not _has_native_binding(plan, remaining_names):
        assert plan.model_path is not None
        source = str(plan.model_path)
        source_kind = "png" if explicit_png_paths else "pack"
        pack_paths = [plan.pack_textures[name] for name in remaining if plan.pack_textures.get(name) is not None]
        if pack_paths:
            await reserve_artifacts([path for path in pack_paths if path is not None], read_only=True)
        for name in remaining:
            image, pack_path = await _load_pack_slot(plan, name)
            slot_images[name] = image
            slot_meta[name] = ("pack", None, Region(width=image.width, height=image.height), str(pack_path))
    else:
        suffix = Path(resolve_filename(filename) or "").suffix.lower()
        source = prepare_filename(filename, anchor=suffix != ".png")
        if not filename:
            await reserve_artifacts([Path(source)], read_only=True)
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
            image = static_png(source)
            slot_images[target_slot] = image
            slot_meta[target_slot] = ("png", None, Region(width=image.width, height=image.height), source)
            for name in remaining:
                if name == target_slot:
                    continue
                pack_img, pack_path = await _load_pack_slot(plan, name)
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
                    pack_img, pack_path = await _load_pack_slot(plan, name)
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
    return ModelSource(report, slot_images)
