"""Compile Java model presets, custom boxes, and static JSON models into shared faces."""

from dataclasses import dataclass, field
import math
from pathlib import Path
from typing import Annotated, Literal, Self

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import AfterValidator, Field, FiniteFloat, model_validator

from ..contracts import STRICT_INTEGER_LITERAL, ContractModel, NonEmptyStr, Region
from ..static_textures import TextureDiagnostic
from .block import DIRECTIONS
from .geometry import (
    UV, UVMode, FaceDirection, Quad, Rotation, Vec3, automatic_uv, boundary_face, build_element_quads,
)
from .version import MinecraftRelease, resolve_minecraft_version

ModelPreset = Literal["cube", "slab", "stairs", "pane", "framed_glass"]
ModelSourceKind = Literal["preset", "elements", "model_json"]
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
    render_layer: RenderLayer | None = Field(default=None, description="Optional expected Alpha class for diagnostics.")
    force_translucent: bool = Field(default=False, description="Force the translucent pass on Java 26.1+.")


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


@dataclass(frozen=True, slots=True)
class ModelElement:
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
    source_kind: ModelSourceKind = "preset"
    model_path: Path | None = None
    parent_chain: tuple[str, ...] = ()
    pack_textures: dict[str, Path | None] = field(default_factory=dict)
    texture_references: dict[str, str] = field(default_factory=dict)
    explicit_slots: frozenset[str] = field(default_factory=frozenset)
    model_diagnostics: tuple[TextureDiagnostic, ...] = ()


class FaceUvMapping(ContractModel):
    element_index: int
    direction: FaceDirection
    uv: tuple[float, float, float, float]
    pixel_rect: Region
    rotation: int
    mirrored_x: bool
    mirrored_y: bool
    auto_uv: bool


class SlotUvSummary(ContractModel):
    width: int
    height: int
    faces: list[FaceUvMapping]
    has_overlapping_uv: bool
    has_mirrored_uv: bool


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
    eps = 1e-6
    au0, av0, au1, av1 = min(first[0], first[2]), min(first[1], first[3]), max(first[0], first[2]), max(first[1], first[3])
    bu0, bv0, bu1, bv1 = min(second[0], second[2]), min(second[1], second[3]), max(second[0], second[2]), max(second[1], second[3])
    return au0 < bu1 - eps and au1 > bu0 + eps and av0 < bv1 - eps and av1 > bv0 + eps


def build_uv_mappings(
    elements: list[ModelElement], slot_sizes: dict[str, tuple[int, int]],
) -> dict[str, SlotUvSummary]:
    """Project compiled model faces onto each slot's pixel coordinates and UV overlap flags."""
    per_slot: dict[str, list[FaceUvMapping]] = {slot: [] for slot in slot_sizes}
    for element_index, element in enumerate(elements):
        for face in element.faces:
            width, height = slot_sizes[face.slot]
            u1, v1, u2, v2 = face.uv
            per_slot[face.slot].append(FaceUvMapping(
                element_index=element_index,
                direction=face.quad.direction,
                uv=face.uv,
                pixel_rect=uv_to_pixel_rect(face.uv, width, height),
                rotation=face.rotation,
                mirrored_x=u1 > u2,
                mirrored_y=v1 > v2,
                auto_uv=face.auto_uv,
            ))

    summaries: dict[str, SlotUvSummary] = {}
    for slot, (width, height) in slot_sizes.items():
        faces = per_slot[slot]
        overlapping = any(
            _uv_boxes_overlap(faces[i].uv, faces[j].uv)
            for i in range(len(faces))
            for j in range(i + 1, len(faces))
        )
        mirrored = any(face.mirrored_x or face.mirrored_y for face in faces)
        summaries[slot] = SlotUvSummary(
            width=width,
            height=height,
            faces=faces,
            has_overlapping_uv=overlapping,
            has_mirrored_uv=mirrored,
        )
    return summaries


def _compile_box(box: ModelElementSpec, mode: UVMode, version: MinecraftRelease) -> ModelElement:
    rotation = box.rotation.resolve(box.start, box.to, version) if box.rotation else None
    overrides = {}
    uvs = {}
    for direction in DIRECTIONS:
        override = box.faces.get(direction, FaceOverride())
        if override is None:
            continue
        overrides[direction] = override
        uvs[direction] = override.uv or automatic_uv(box.start, box.to, direction, mode)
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
    return ModelElement(box.start, box.to, rotation, faces)


def plan_model(
    minecraft_version: str, preset: ModelPreset | None, elements: Elements | None,
    textures: Bindings | None, uv_mode: UVMode,
) -> ModelPlan:
    version = resolve_minecraft_version(minecraft_version, feature="model")
    selected = (preset or "cube") if elements is None else None
    boxes = _PRESETS[selected] if selected else elements
    compiled = []
    for index, box in enumerate(boxes):
        try:
            compiled.append(_compile_box(box, uv_mode, version))
        except (ValueError, ToolError) as exc:
            raise ToolError(f"elements[{index}]: {exc}") from exc
    slots = dict.fromkeys(face.slot for element in compiled for face in element.faces)
    supplied = textures or {}
    unused = supplied.keys() - slots.keys()
    if unused:
        raise ToolError(f"Unused textures: {', '.join(sorted(unused))}. Model slots: {', '.join(slots)}")
    bindings = {key: supplied.get(key, TextureSlotBinding()) for key in slots}
    if "texture_object" not in version.verified and any(b.force_translucent for b in bindings.values()):
        raise ToolError("force_translucent requires minecraft_version='26.1' or later. Omit it for ordinary glass.")
    return ModelPlan(
        version=version,
        preset=selected,
        uv_mode=uv_mode,
        elements=compiled,
        bindings=bindings,
        source_kind="preset" if selected else "elements",
        explicit_slots=frozenset(supplied),
    )
