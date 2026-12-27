"""Compile Java model presets, custom boxes, and static JSON models into shared faces."""

from dataclasses import dataclass, field
from itertools import combinations
import json
import math
from pathlib import Path
from typing import Annotated, Literal, Self

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import AfterValidator, Field, FiniteFloat, ValidationError, model_validator

from ..contracts import STRICT_INTEGER_LITERAL, ContractModel, NonEmptyStr, PositiveInt, Region
from ..static_textures import TextureDiagnostic
from .block import DIRECTIONS
from .geometry import (
    UV, UVMode, FaceDirection, HorizontalFacing, Quad, Rotation, Vec3, automatic_uv, boundary_face,
    build_element_quads, coplanar_overlap,
)
from .version import MinecraftRelease, resolve_minecraft_version

ModelPreset = Literal["cube", "slab", "stairs", "pane", "framed_glass"]
ModelSourceKind = Literal["preset", "elements", "model_json"]
ModelSpecSource = Literal["explicit", "embedded"]
UVDetail = Literal["summary", "full"]
RenderLayer = Literal["solid", "cutout", "translucent"]
Coordinate = Annotated[float, Field(ge=-16, le=32)]
Point3 = tuple[Coordinate, Coordinate, Coordinate]
Texel = Annotated[float, Field(ge=0, le=16)]


def _slot(name: str) -> str:
    if name in (".", "..", "particle"):
        raise ValueError("Choose a texture slot other than '.', '..' or the reserved 'particle'")
    return name


SlotName = Annotated[str, Field(pattern=r"^[a-z0-9._-]+$"), AfterValidator(_slot)]


class TextureSlotBinding(ContractModel):
    slice_name: NonEmptyStr | None = Field(default=None, description="Defaults to the slot name.")
    group: NonEmptyStr | None = Field(default=None, description="Isolate this top-level group before sampling.")
    png_path: NonEmptyStr | None = Field(
        default=None, description="Read this slot directly from a static PNG file instead of the project.",
    )
    render_layer: RenderLayer | None = Field(default=None, description="Optional expected Alpha class for diagnostics.")
    force_translucent: bool = Field(default=False, description="Force the translucent pass on Java 26.1+.")

    @model_validator(mode="after")
    def check_source_exclusivity(self) -> Self:
        if self.png_path is not None and (self.slice_name is not None or self.group is not None):
            raise ValueError("png_path cannot be combined with slice_name or group")
        return self


class FaceOverride(ContractModel):
    texture: SlotName | None = None
    uv: tuple[Texel, Texel, Texel, Texel] | None = Field(default=None, description="u1,v1,u2,v2 in 0..16. Reverse to mirror.")
    rotation: Annotated[Literal[0, 90, 180, 270], STRICT_INTEGER_LITERAL] = 0
    cull: bool = Field(default=True, description="Allow automatic culling at block boundaries.")


class ElementRotation(ContractModel):
    x: FiniteFloat = 0
    y: FiniteFloat = 0
    z: FiniteFloat = 0
    origin: Point3 | None = Field(default=None, description="Defaults to the box center.")
    rescale: bool = False

    def resolve(self, start: Vec3, end: Vec3, version: MinecraftRelease) -> Rotation | None:
        angles = self.x, self.y, self.z
        if not any(angles):
            return None
        version.validate_rotation(angles)
        center = tuple((a + b) / 2 for a, b in zip(start, end, strict=True))
        return Rotation(angles, self.origin or center, self.rescale)


class ModelElementSpec(ContractModel):
    start: Point3 = Field(default=(0, 0, 0), alias="from")
    to: Point3 = (16, 16, 16)
    texture: SlotName = "all"
    rotation: ElementRotation | None = Field(default=None, description="Degrees in X, Y, Z order. For example, set y to 45.")
    faces: dict[FaceDirection, FaceOverride | None] = Field(
        default_factory=dict, description="Override individual faces. A null value removes that face.",
    )

    @model_validator(mode="after")
    def check_bounds(self) -> Self:
        lengths = [b - a for a, b in zip(self.start, self.to, strict=True)]
        if min(lengths) < 0 or lengths.count(0) > 1:
            raise ValueError("Require from <= to with at least two positive dimensions")
        return self


Elements = Annotated[list[ModelElementSpec], Field(min_length=1)]
Bindings = dict[SlotName, TextureSlotBinding]


def _box(start: Vec3, end: Vec3, texture: str = "all", *, omit: tuple[FaceDirection, ...] = ()) -> ModelElementSpec:
    return ModelElementSpec.model_validate({
        "from": start, "to": end, "texture": texture, "faces": dict.fromkeys(omit),
    })


_PRESETS: dict[ModelPreset, list[ModelElementSpec]] = {
    "cube": [ModelElementSpec()],
    "slab": [_box((0, 0, 0), (16, 8, 16))],
    "stairs": [
        _box((0, 0, 0), (16, 8, 8), omit=("south", "up")),
        _box((0, 0, 8), (16, 8, 16), omit=("north",)),
        _box((0, 8, 0), (16, 16, 8), omit=("down",)),
    ],
    "pane": [_box((0, 0, 7), (16, 16, 9))],
    "framed_glass": [
        _box((0, 0, 6), (16, 2, 10), "frame"),
        _box((0, 14, 6), (16, 16, 10), "frame"),
        _box((0, 2, 6), (2, 14, 10), "frame", omit=("up", "down")),
        _box((14, 2, 6), (16, 14, 10), "frame", omit=("up", "down")),
        _box((2, 2, 8), (14, 14, 8), "glass"),
    ],
}


@dataclass(frozen=True, slots=True)
class ModelFace:
    quad: Quad
    slot: str
    uv: UV
    rotation: int
    cullface: FaceDirection | None
    auto_uv: bool
    force_translucent: bool = False


@dataclass(frozen=True, slots=True)
class ModelElement:
    index: int
    start: Vec3
    end: Vec3
    rotation: Rotation | None
    faces: list[ModelFace]


@dataclass(frozen=True, slots=True)
class ModelPlan:
    version: MinecraftRelease
    preset: ModelPreset | None
    uv_mode: UVMode
    elements: list[ModelElement]
    bindings: Bindings
    front_facing: HorizontalFacing = "north"
    source_kind: ModelSourceKind = "preset"
    spec_source: ModelSpecSource = "explicit"
    model_path: Path | None = None
    parent_chain: tuple[str, ...] = ()
    pack_textures: dict[str, Path | None] = field(default_factory=dict)
    texture_references: dict[str, str] = field(default_factory=dict)
    slot_aliases: dict[str, str] = field(default_factory=dict)
    explicit_slots: frozenset[str] = field(default_factory=frozenset)
    model_diagnostics: tuple[TextureDiagnostic, ...] = ()

    def forces_translucency(self, face: ModelFace) -> bool:
        return face.force_translucent or self.bindings[face.slot].force_translucent


class EmbeddedModelSpec(ContractModel):
    schema_version: Literal[1] = 1
    source_kind: ModelSourceKind
    minecraft_version: NonEmptyStr
    uv_mode: UVMode = "auto_relative"
    front_facing: HorizontalFacing = "north"
    preset: ModelPreset | None = None
    elements: list[ModelElementSpec] | None = None
    model_path: NonEmptyStr | None = None
    resource_roots: list[NonEmptyStr] | None = None
    texture_size: PositiveInt = 16
    uv_guide_layer: NonEmptyStr | None = None

    @model_validator(mode="after")
    def check_source_payload(self) -> Self:
        if self.source_kind == "preset" and self.preset is None:
            raise ValueError("Embedded preset spec requires preset")
        if self.source_kind == "elements" and not self.elements:
            raise ValueError("Embedded elements spec requires elements")
        if self.source_kind == "model_json" and self.model_path is None:
            raise ValueError("Embedded model_json spec requires model_path")
        return self


def parse_embedded_model_spec(raw: str) -> EmbeddedModelSpec:
    """Validate an embedded Aseprite model spec string at the boundary."""
    try:
        decoded = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ToolError(f"Embedded Minecraft model spec is not valid JSON: {exc}") from exc
    if not isinstance(decoded, dict):
        raise ToolError("Embedded Minecraft model spec must be a JSON object")
    version = decoded.get("schema_version")
    if version != 1:
        raise ToolError(
            f"Unsupported embedded Minecraft model spec schema_version={version!r}; expected 1."
        )
    try:
        return EmbeddedModelSpec.model_validate(decoded)
    except ValidationError as exc:
        raise ToolError(f"Invalid embedded Minecraft model spec: {exc}") from exc


_NON_SQUARE_TEXEL_THRESHOLD = 1.25
_MIXED_TEXEL_DENSITY_THRESHOLD = 1.5
_SUBPIXEL_UV_EPSILON = 1e-4


class FaceUvMapping(ContractModel):
    element_index: int
    direction: FaceDirection
    cullface: FaceDirection | None
    uv: tuple[float, float, float, float]
    pixel_rect: Region
    rotation: int
    mirrored_x: bool
    mirrored_y: bool
    auto_uv: bool
    face_width: float
    face_height: float
    sample_width_px: float
    sample_height_px: float
    texel_density_x: float
    texel_density_y: float
    texel_aspect_ratio: float | None = None


class SlotUvSummary(ContractModel):
    width: int
    height: int
    face_count: int
    faces: list[FaceUvMapping] | None = Field(default=None, exclude_if=lambda value: value is None)
    has_overlapping_uv: bool
    has_mirrored_uv: bool


def format_uv_mappings(
    uv_mappings: dict[str, SlotUvSummary], detail: UVDetail,
) -> dict[str, SlotUvSummary]:
    if detail == "full":
        return uv_mappings
    return {
        slot: summary.model_copy(update={"faces": None})
        for slot, summary in uv_mappings.items()
    }


def uv_to_pixel_rect(uv: UV, width: int, height: int) -> Region:
    """Convert Java 0..16 UV bounds into an inclusive pixel Region within (width, height)."""
    u1, v1, u2, v2 = uv
    u_min, u_max = min(u1, u2), max(u1, u2)
    v_min, v_max = min(v1, v2), max(v1, v2)
    x0 = max(0, min(width - 1, math.floor(u_min * width / 16)))
    y0 = max(0, min(height - 1, math.floor(v_min * height / 16)))
    x1 = max(x0 + 1, min(width, math.ceil(u_max * width / 16)))
    y1 = max(y0 + 1, min(height, math.ceil(v_max * height / 16)))
    return Region(x=x0, y=y0, width=x1 - x0, height=y1 - y0)


def _uv_boxes_overlap(first: UV, second: UV) -> bool:
    for axis in (0, 1):
        a0, a1 = sorted(first[axis::2])
        b0, b1 = sorted(second[axis::2])
        if min(a1, b1) - max(a0, b0) <= 1e-6:
            return False
    return True


def build_uv_mappings(
    elements: list[ModelElement], slot_sizes: dict[str, tuple[int, int]],
) -> dict[str, SlotUvSummary]:
    """Project compiled model faces onto each slot's pixel coordinates, texel density, and UV overlap flags."""
    per_slot: dict[str, list[FaceUvMapping]] = {slot: [] for slot in slot_sizes}
    for element in elements:
        for face in element.faces:
            width, height = slot_sizes[face.slot]
            u1, v1, u2, v2 = face.uv
            v0, v1_pt, _, v3 = face.quad.vertices
            face_width = math.dist(v0, v3)
            face_height = math.dist(v0, v1_pt)
            u_span_px = abs(u2 - u1) * width / 16.0
            v_span_px = abs(v2 - v1) * height / 16.0
            if face.rotation in (90, 270):
                sample_width_px, sample_height_px = v_span_px, u_span_px
            else:
                sample_width_px, sample_height_px = u_span_px, v_span_px
            density_x = sample_width_px / face_width if face_width > 0 else 0.0
            density_y = sample_height_px / face_height if face_height > 0 else 0.0
            aspect = (
                round(max(density_x, density_y) / min(density_x, density_y), 4)
                if density_x > 0 and density_y > 0
                else None
            )
            per_slot[face.slot].append(FaceUvMapping(
                element_index=element.index,
                direction=face.quad.direction,
                cullface=face.cullface,
                uv=face.uv,
                pixel_rect=uv_to_pixel_rect(face.uv, width, height),
                rotation=face.rotation,
                mirrored_x=u1 > u2,
                mirrored_y=v1 > v2,
                auto_uv=face.auto_uv,
                face_width=round(face_width, 4),
                face_height=round(face_height, 4),
                sample_width_px=round(sample_width_px, 4),
                sample_height_px=round(sample_height_px, 4),
                texel_density_x=round(density_x, 4),
                texel_density_y=round(density_y, 4),
                texel_aspect_ratio=aspect,
            ))

    summaries: dict[str, SlotUvSummary] = {}
    for slot, (width, height) in slot_sizes.items():
        faces = per_slot[slot]
        overlapping = any(_uv_boxes_overlap(a.uv, b.uv) for a, b in combinations(faces, 2))
        mirrored = any(face.mirrored_x or face.mirrored_y for face in faces)
        summaries[slot] = SlotUvSummary(
            width=width,
            height=height,
            face_count=len(faces),
            faces=faces,
            has_overlapping_uv=overlapping,
            has_mirrored_uv=mirrored,
        )
    return summaries


def _has_subpixel_uv(face: FaceUvMapping, width: int, height: int) -> bool:
    u1, v1, u2, v2 = face.uv
    coords = (u1 * width / 16.0, v1 * height / 16.0, u2 * width / 16.0, v2 * height / 16.0)
    return any(abs(value - round(value)) > _SUBPIXEL_UV_EPSILON for value in coords)


def _coplanar_diagnostics(elements: list[ModelElement]) -> list[TextureDiagnostic]:
    planes: dict[tuple[float, ...], list[tuple[int, Quad]]] = {}
    for element in elements:
        for face in element.faces:
            planes.setdefault(face.quad.oriented_plane, []).append((element.index, face.quad))

    findings = []
    for surfaces in planes.values():
        for (i, a), (j, b) in combinations(surfaces, 2):
            if not coplanar_overlap(a, b):
                continue
            findings.append(TextureDiagnostic(
                level="info", code="coplanar_faces", slot="model",
                message=(
                    f"Same-facing overlap on this plane, first on "
                    f"elements[{i}].{a.direction} and elements[{j}].{b.direction}. "
                    "Check for intentional overlays or z-fighting."
                ),
            ))
            break
    return findings


def collect_model_diagnostics(
    plan: ModelPlan, uv_mappings: dict[str, SlotUvSummary],
) -> list[TextureDiagnostic]:
    """Check the same transformed geometry and sampling footprints before painting and at delivery."""
    findings = [*plan.model_diagnostics, *_coplanar_diagnostics(plan.elements)]
    density_samples: list[tuple[float, str, FaceUvMapping]] = []
    subpixel_slots: list[tuple[str, int, FaceUvMapping, int, int]] = []

    for slot_name, summary in uv_mappings.items():
        faces = summary.faces or ()
        collapsed = [face for face in faces if face.texel_aspect_ratio is None]
        if collapsed:
            first_face = collapsed[0]
            findings.append(TextureDiagnostic(
                level="warning", code="collapsed_uv", slot=slot_name,
                message=(
                    f"{len(collapsed)} face(s) sample a zero-width or zero-height UV region "
                    f"(first: elements[{first_face.element_index}].{first_face.direction}). "
                    "Check whether constant sampling is intentional."
                ),
            ))
        non_square = [
            face for face in faces
            if face.texel_aspect_ratio is not None and face.texel_aspect_ratio > _NON_SQUARE_TEXEL_THRESHOLD
        ]
        if non_square:
            worst = max(non_square, key=lambda face: face.texel_aspect_ratio or 0.0)
            findings.append(TextureDiagnostic(
                level="warning",
                code="non_square_texels",
                slot=slot_name,
                message=(
                    f"{len(non_square)} face(s) in slot '{slot_name}' have stretched non-square texels "
                    f"(worst: elements[{worst.element_index}].{worst.direction} "
                    f"aspect={worst.texel_aspect_ratio:.2f}x, "
                    f"{worst.texel_density_x:.2f}x{worst.texel_density_y:.2f} texels/unit)."
                ),
            ))

        subpixel = [face for face in faces if _has_subpixel_uv(face, summary.width, summary.height)]
        if subpixel:
            subpixel_slots.append((slot_name, len(subpixel), subpixel[0], summary.width, summary.height))

        for face in faces:
            if face.texel_density_x > 0 and face.texel_density_y > 0:
                density_samples.append((math.sqrt(face.texel_density_x * face.texel_density_y), slot_name, face))

    if subpixel_slots:
        if len(subpixel_slots) == 1:
            slot_name, count, first, width, height = subpixel_slots[0]
            findings.append(TextureDiagnostic(
                level="info",
                code="subpixel_uv",
                slot=slot_name,
                message=(
                    f"{count} face(s) in slot '{slot_name}' have fractional pixel UV edges "
                    f"(first: elements[{first.element_index}].{first.direction} "
                    f"uv={list(first.uv)} on {width}x{height})."
                ),
            ))
        else:
            total = sum(item[1] for item in subpixel_slots)
            slot_list = ", ".join(item[0] for item in subpixel_slots)
            first_slot, _, first, width, height = subpixel_slots[0]
            findings.append(TextureDiagnostic(
                level="info",
                code="subpixel_uv",
                slot="model",
                message=(
                    f"{total} face(s) across {len(subpixel_slots)} slot(s) [{slot_list}] have fractional pixel UV edges "
                    f"(first: {first_slot} elements[{first.element_index}].{first.direction} "
                    f"uv={list(first.uv)} on {width}x{height})."
                ),
            ))

    if len(density_samples) >= 2:
        densest = max(density_samples, key=lambda item: item[0])
        sparsest = min(density_samples, key=lambda item: item[0])
        ratio = densest[0] / sparsest[0]
        if ratio > _MIXED_TEXEL_DENSITY_THRESHOLD:
            findings.append(TextureDiagnostic(
                level="warning",
                code="mixed_texel_density",
                slot="model",
                message=(
                    f"Mixed texel density across model faces ({ratio:.2f}x): "
                    f"densest {densest[1]} elements[{densest[2].element_index}].{densest[2].direction} "
                    f"({densest[0]:.2f} texels/unit) vs sparsest "
                    f"{sparsest[1]} elements[{sparsest[2].element_index}].{sparsest[2].direction} "
                    f"({sparsest[0]:.2f} texels/unit)."
                ),
            ))

    return sorted(findings, key=lambda item: 0 if item.level == "warning" else 1)


def _compile_box(index: int, box: ModelElementSpec, mode: UVMode, version: MinecraftRelease) -> ModelElement:
    rotation = box.rotation.resolve(box.start, box.to, version) if box.rotation else None
    overrides = {}
    uvs = {}
    for direction in DIRECTIONS:
        override = box.faces.get(direction, FaceOverride())
        if override is None:
            continue
        overrides[direction] = override
        uvs[direction] = override.uv or automatic_uv(
            box.start, box.to, direction, mode, rotation=override.rotation,
        )
    turns = {key: face.rotation for key, face in overrides.items()}
    quads = build_element_quads(box.start, box.to, uvs, rotation=rotation, uv_rotations=turns, shade=True)
    if not quads:
        raise ToolError("Each element needs a visible, non-degenerate face")
    faces = []
    for quad in quads:
        override = overrides[quad.direction]
        faces.append(ModelFace(
            quad, override.texture or box.texture, uvs[quad.direction], override.rotation,
            boundary_face(quad, rotation) if override.cull else None, override.uv is None,
        ))
    return ModelElement(index, box.start, box.to, rotation, faces)


def resolve_slot_bindings(
    version: MinecraftRelease, elements: list[ModelElement], supplied: Bindings, aliases: dict[str, str],
) -> tuple[Bindings, frozenset[str]]:
    """Bind each editable sprite once, retaining face-specific render passes from Java models."""
    slots = dict.fromkeys(face.slot for element in elements for face in element.faces)
    unused = supplied.keys() - slots.keys() - aliases.keys()
    if unused:
        raise ToolError(f"Unused textures: {', '.join(sorted(unused))}. Model slots: {', '.join(slots)}")

    overrides: Bindings = {}
    for name, binding in supplied.items():
        slot = aliases.get(name, name)
        if slot in overrides and overrides[slot] != binding:
            raise ToolError(f"Conflicting bindings for shared sprite slot '{slot}'. Bind '{slot}' once.")
        overrides[slot] = binding
    if "texture_object" not in version.verified and (
        any(binding.force_translucent for binding in overrides.values())
        or any(face.force_translucent for element in elements for face in element.faces)
    ):
        raise ToolError("force_translucent requires minecraft_version='26.1' or later. Omit it for ordinary glass.")
    bindings = {key: overrides.get(key, TextureSlotBinding()) for key in slots}
    return bindings, frozenset(overrides)


def plan_model(
    minecraft_version: str, preset: ModelPreset | None, elements: Elements | None,
    textures: Bindings | None, uv_mode: UVMode, *,
    front_facing: HorizontalFacing = "north", spec_source: ModelSpecSource = "explicit",
) -> ModelPlan:
    version = resolve_minecraft_version(minecraft_version, feature="model")
    selected = (preset or "cube") if elements is None else None
    boxes = _PRESETS[selected] if selected else elements
    compiled = []
    for index, box in enumerate(boxes):
        try:
            compiled.append(_compile_box(index, box, uv_mode, version))
        except (ValueError, ToolError) as exc:
            raise ToolError(f"elements[{index}]: {exc}") from exc
    bindings, explicit_slots = resolve_slot_bindings(version, compiled, textures or {}, aliases={})
    return ModelPlan(
        version=version,
        preset=selected,
        uv_mode=uv_mode,
        elements=compiled,
        bindings=bindings,
        front_facing=front_facing,
        source_kind="preset" if selected else "elements",
        spec_source=spec_source,
        explicit_slots=explicit_slots,
    )
