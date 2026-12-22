"""Shared Minecraft Java Edition single-block plant models, stage resolution, and diagnostics."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math
from pathlib import Path
import re
import tempfile
from typing import Annotated, Literal

from PIL import Image, UnidentifiedImageError
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import AfterValidator, Field

from .contracts import TEXTURE_FRAME_SELECTION, ContractModel, NonnegativeInt, Region
from .editing import NATIVE_EXTENSIONS
from .inspection import read_sprite_info
from .minecraft_version import MinecraftPlantVersion, PlantModelName
from .operations import run_operation
from .pixel_metrics import Coordinate, PixelGrid, alpha_counts
from .region_read import MAX_REGION_PIXELS, check_region_budget
from .results import SpriteInfo

Vec3 = tuple[float, float, float]
Vec2 = tuple[float, float]
PlantView = Literal["isometric", "front", "side", "top"]
GroundBlock = Literal["grass_block", "farmland", "dirt"]
PlantGround = Literal["auto", "grass_block", "farmland", "dirt", "none"]
FaceDirection = Literal["north", "south", "east", "west", "up", "down"]

DEFAULT_MODEL_TEMPLATES: tuple[PlantModelName, ...] = ("cross", "crop")
SINGLE_STAGE_DEFAULT_VIEWS: tuple[PlantView, ...] = ("isometric", "front", "side", "top")
MULTI_STAGE_DEFAULT_VIEWS: tuple[PlantView, ...] = ("isometric",)
SEMI_TRANSPARENT_SAMPLE_LIMIT = 16

_GROWTH_PROPERTY_RE = re.compile(r"^[a-z0-9_]+$")


def _unique_items[T](values: list[T], field_name: str) -> list[T]:
    if len(set(values)) != len(values):
        raise ValueError(f"{field_name} must not contain duplicates")
    return values


def _unique_model_templates(values: list[PlantModelName]) -> list[PlantModelName]:
    return _unique_items(values, "model_templates")


def _unique_plant_views(values: list[PlantView]) -> list[PlantView]:
    return _unique_items(values, "views")


AgeRange = Annotated[list[NonnegativeInt], Field(min_length=2, max_length=2)]
PlantModelSelection = Annotated[
    list[PlantModelName],
    Field(min_length=1, max_length=2, json_schema_extra={"uniqueItems": True}),
    AfterValidator(_unique_model_templates),
]
PlantViewSelection = Annotated[
    list[PlantView],
    Field(min_length=1, max_length=4, json_schema_extra={"uniqueItems": True}),
    AfterValidator(_unique_plant_views),
]


@dataclass(frozen=True, slots=True)
class PlantQuad:
    """Single-sided textured quad in Minecraft block coordinates (0..16 per axis)."""

    vertices: tuple[Vec3, Vec3, Vec3, Vec3]
    uvs: tuple[Vec2, Vec2, Vec2, Vec2]
    normal: Vec3
    shade: bool = False


@dataclass(frozen=True, slots=True)
class PlantModel:
    """Shared Minecraft plant template consumed by both 3D review and resource export."""

    name: PlantModelName
    parent_model: str
    texture_slot: str
    default_ground: GroundBlock
    base_y: float
    top_y: float
    alpha_cutoff: float
    ambient_occlusion: bool
    shade: bool
    quads: tuple[PlantQuad, ...]


@dataclass(frozen=True, slots=True)
class StagePixelMetrics:
    """Objective per-frame pixel diagnostics in source texture coordinates."""

    visible_bounds: Region | None
    bottom_gap: int
    semi_transparent_pixels: int
    semi_transparent_samples: tuple[Coordinate, ...]


@dataclass(frozen=True, slots=True)
class PlantStage:
    """One resolved growth stage backed by its composited square RGBA texture."""

    frame_index: int
    stage_index: int
    age_range: tuple[int, int] | None
    image: Image.Image
    rgba_bytes: bytes
    metrics: StagePixelMetrics


class PlantDiagnostic(ContractModel):
    """Objective pixel or stage-mapping finding reported by review and export."""

    level: Literal["warning", "info"]
    code: Literal["empty_frame", "semi_transparent_pixels", "bottom_gap", "duplicate_adjacent_stage"]
    message: str
    frame_index: int
    stage_index: int
    other_frame_index: int | None = None
    other_stage_index: int | None = None
    bottom_gap: int | None = None
    semi_transparent_pixels: int | None = None
    semi_transparent_samples: list[Coordinate] | None = None


@dataclass(frozen=True, slots=True)
class LoadedPlantSource:
    """Parsed plant project or external PNG with validated stages and diagnostics."""

    filename: str
    source_kind: Literal["native", "png"]
    canvas_size: int
    growth_property: str | None
    stages: tuple[PlantStage, ...]
    diagnostics: tuple[PlantDiagnostic, ...]

    @property
    def is_growth(self) -> bool:
        return self.growth_property is not None


def _rotate_y(point: Vec3, origin: Vec3, angle_degrees: float, rescale: bool) -> Vec3:
    rad = math.radians(angle_degrees)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    # Minecraft FaceBakery rescales rotated elements along the non-axis plane by 1 / cos(angle).
    scale = (1.0 / abs(cos_a)) if rescale else 1.0
    dx = point[0] - origin[0]
    dz = point[2] - origin[2]
    rx = (dx * cos_a + dz * sin_a) * scale + origin[0]
    rz = (-dx * sin_a + dz * cos_a) * scale + origin[2]
    return rx, point[1], rz


def _rotate_normal_y(normal: Vec3, angle_degrees: float) -> Vec3:
    rad = math.radians(angle_degrees)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    nx, ny, nz = normal
    return nx * cos_a + nz * sin_a, ny, -nx * sin_a + nz * cos_a


def build_element_quads(
    from_pt: Vec3,
    to_pt: Vec3,
    faces: dict[FaceDirection, tuple[float, float, float, float]],
    *,
    rotation: tuple[Vec3, float, bool] | None = None,
    shade: bool = False,
) -> tuple[PlantQuad, ...]:
    """Convert one Minecraft model element into CCW single-sided quads with exact vanilla UVs."""
    x0, y0, z0 = from_pt
    x1, y1, z1 = to_pt

    face_geometry: dict[FaceDirection, tuple[tuple[Vec3, Vec3, Vec3, Vec3], Vec3]] = {
        "south": (
            ((x0, y1, z1), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1)),
            (0.0, 0.0, 1.0),
        ),
        "north": (
            ((x1, y1, z0), (x1, y0, z0), (x0, y0, z0), (x0, y1, z0)),
            (0.0, 0.0, -1.0),
        ),
        "east": (
            ((x1, y1, z1), (x1, y0, z1), (x1, y0, z0), (x1, y1, z0)),
            (1.0, 0.0, 0.0),
        ),
        "west": (
            ((x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1)),
            (-1.0, 0.0, 0.0),
        ),
        "up": (
            ((x0, y1, z0), (x0, y1, z1), (x1, y1, z1), (x1, y1, z0)),
            (0.0, 1.0, 0.0),
        ),
        "down": (
            ((x0, y0, z1), (x0, y0, z0), (x1, y0, z0), (x1, y0, z1)),
            (0.0, -1.0, 0.0),
        ),
    }

    quads: list[PlantQuad] = []
    for direction in faces:
        u1, v1, u2, v2 = faces[direction]
        corners, normal = face_geometry[direction]
        if rotation is not None:
            origin, angle_degrees, rescale = rotation
            corners = (
                _rotate_y(corners[0], origin, angle_degrees, rescale),
                _rotate_y(corners[1], origin, angle_degrees, rescale),
                _rotate_y(corners[2], origin, angle_degrees, rescale),
                _rotate_y(corners[3], origin, angle_degrees, rescale),
            )
            normal = _rotate_normal_y(normal, angle_degrees)

        nu1, nv1, nu2, nv2 = u1 / 16.0, v1 / 16.0, u2 / 16.0, v2 / 16.0
        uvs: tuple[Vec2, Vec2, Vec2, Vec2] = (
            (nu1, nv1),
            (nu1, nv2),
            (nu2, nv2),
            (nu2, nv1),
        )
        quads.append(PlantQuad(vertices=corners, uvs=uvs, normal=normal, shade=shade))
    return tuple(quads)


def _cross_quads() -> tuple[PlantQuad, ...]:
    origin: Vec3 = (8.0, 8.0, 8.0)
    plane_a = build_element_quads(
        (0.8, 0.0, 8.0),
        (15.2, 16.0, 8.0),
        {"north": (0.0, 0.0, 16.0, 16.0), "south": (0.0, 0.0, 16.0, 16.0)},
        rotation=(origin, 45.0, True),
        shade=False,
    )
    plane_b = build_element_quads(
        (8.0, 0.0, 0.8),
        (8.0, 16.0, 15.2),
        {"west": (0.0, 0.0, 16.0, 16.0), "east": (0.0, 0.0, 16.0, 16.0)},
        rotation=(origin, 45.0, True),
        shade=False,
    )
    return *plane_a, *plane_b


def _crop_quads() -> tuple[PlantQuad, ...]:
    # Vanilla minecraft:block/crop places four double-sided planes at X/Z = 4 and 12, Y = -1..15,
    # mirroring opposite face U coordinates so both sides match and paired parallel planes alternate.
    return (
        *build_element_quads(
            (4.0, -1.0, 0.0),
            (4.0, 15.0, 16.0),
            {"west": (0.0, 0.0, 16.0, 16.0), "east": (16.0, 0.0, 0.0, 16.0)},
            shade=False,
        ),
        *build_element_quads(
            (12.0, -1.0, 0.0),
            (12.0, 15.0, 16.0),
            {"west": (16.0, 0.0, 0.0, 16.0), "east": (0.0, 0.0, 16.0, 16.0)},
            shade=False,
        ),
        *build_element_quads(
            (0.0, -1.0, 4.0),
            (16.0, 15.0, 4.0),
            {"north": (0.0, 0.0, 16.0, 16.0), "south": (16.0, 0.0, 0.0, 16.0)},
            shade=False,
        ),
        *build_element_quads(
            (0.0, -1.0, 12.0),
            (16.0, 15.0, 12.0),
            {"north": (16.0, 0.0, 0.0, 16.0), "south": (0.0, 0.0, 16.0, 16.0)},
            shade=False,
        ),
    )


_CROSS_QUADS = _cross_quads()
_CROP_QUADS = _crop_quads()


def build_plant_model(model_name: PlantModelName, version: MinecraftPlantVersion) -> PlantModel:
    """Build the shared plant model definition for a verified Minecraft Java Edition version."""
    version.require_model(model_name)
    profile = version.profile
    if model_name == "cross":
        return PlantModel(
            name="cross",
            parent_model=profile.parent_models["cross"],
            texture_slot=profile.texture_slots["cross"],
            default_ground="grass_block",
            base_y=0.0,
            top_y=16.0,
            alpha_cutoff=profile.alpha_cutoff,
            ambient_occlusion=False,
            shade=False,
            quads=_CROSS_QUADS,
        )
    return PlantModel(
        name="crop",
        parent_model=profile.parent_models["crop"],
        texture_slot=profile.texture_slots["crop"],
        default_ground="farmland",
        base_y=-1.0,
        top_y=15.0,
        alpha_cutoff=profile.alpha_cutoff,
        ambient_occlusion=False,
        shade=False,
        quads=_CROP_QUADS,
    )


def validate_growth_property(growth_property: str) -> str:
    if not _GROWTH_PROPERTY_RE.fullmatch(growth_property):
        raise ToolError(
            f"Invalid growth_property {growth_property!r}: use lowercase ASCII letters, digits, and underscores only."
        )
    return growth_property


def resolve_age_ranges(
    frame_indices: Sequence[int],
    age_ranges: Sequence[Sequence[int]] | None,
    growth_property: str,
) -> tuple[str | None, list[tuple[int, int] | None]]:
    """Validate and resolve per-stage inclusive integer age ranges from selected frames."""
    validated_property = validate_growth_property(growth_property)
    if age_ranges is None:
        if len(frame_indices) == 1:
            return None, [None]
        return validated_property, [(index, index) for index in range(len(frame_indices))]

    if len(age_ranges) != len(frame_indices):
        raise ToolError(
            f"age_ranges length ({len(age_ranges)}) must match the number of selected frames ({len(frame_indices)})"
        )

    resolved: list[tuple[int, int]] = []
    for index, pair in enumerate(age_ranges):
        if len(pair) != 2:
            raise ToolError(f"age_ranges[{index}] must contain exactly [start, end]")
        start, end = pair[0], pair[1]
        if start < 0 or end < 0:
            raise ToolError(f"age_ranges[{index}] ({[start, end]}) must use non-negative integers")
        if start > end:
            raise ToolError(f"age_ranges[{index}] ({[start, end]}) has start > end")
        if resolved:
            prev_end = resolved[-1][1]
            if start <= prev_end:
                raise ToolError(
                    f"age_ranges[{index}] ({[start, end]}) overlaps or is out of order after "
                    f"age_ranges[{index - 1}] ({list(resolved[-1])})"
                )
            if start != prev_end + 1:
                raise ToolError(
                    f"age_ranges[{index}] ({[start, end]}) leaves a gap after "
                    f"age_ranges[{index - 1}] ({list(resolved[-1])}); expected start {prev_end + 1}"
                )
        resolved.append((start, end))

    return validated_property, list(resolved)


def is_png_path(path: str) -> bool:
    return Path(path).suffix.lower() == ".png"


def is_native_project_path(path: str) -> bool:
    return Path(path).suffix.lower() in NATIVE_EXTENSIONS


def _select_native_frames(info: SpriteInfo, frame_index: int | None, tag_name: str) -> list[int]:
    TEXTURE_FRAME_SELECTION.select({"frame_index": frame_index, "tag_name": tag_name})
    if frame_index is not None:
        if not 1 <= frame_index <= info["frames"]:
            raise ToolError(
                f"Frame index {frame_index} out of range (sprite has {info['frames']} frames, 1-based)"
            )
        return [frame_index]
    if tag_name:
        for item in info["tags"]:
            if item["name"] == tag_name:
                # Always read left-to-right regardless of tag playback direction or frame durations.
                return list(range(item["from"], item["to"] + 1))
        raise ToolError(f"Tag not found: {tag_name}")
    return list(range(1, info["frames"] + 1))


def analyze_stage_pixels(image: Image.Image) -> tuple[bytes, StagePixelMetrics]:
    """Compute visible pixel bounds, bottom gap, and semi-transparent pixel samples."""
    width, height = image.size
    rgba = image.tobytes()
    region = Region(x=0, y=0, width=width, height=height)
    grid = PixelGrid(region, rgba)
    counts = alpha_counts(grid, SEMI_TRANSPARENT_SAMPLE_LIMIT)

    min_x, min_y = width, height
    max_x, max_y = -1, -1
    for y in range(height):
        row_offset = y * width * 4
        for x in range(width):
            if rgba[row_offset + x * 4 + 3] > 0:
                if x < min_x:
                    min_x = x
                if x > max_x:
                    max_x = x
                if y < min_y:
                    min_y = y
                if y > max_y:
                    max_y = y

    if max_x < min_x:
        visible_bounds = None
        bottom_gap = height
    else:
        visible_bounds = Region(x=min_x, y=min_y, width=max_x - min_x + 1, height=max_y - min_y + 1)
        bottom_gap = height - (max_y + 1)

    metrics = StagePixelMetrics(
        visible_bounds=visible_bounds,
        bottom_gap=bottom_gap,
        semi_transparent_pixels=counts.semi_transparent,
        semi_transparent_samples=tuple(counts.samples),
    )
    return rgba, metrics


def build_stage_diagnostics(stages: Sequence[PlantStage]) -> tuple[PlantDiagnostic, ...]:
    """Collect objective warning and info diagnostics across all resolved plant stages."""
    diagnostics: list[PlantDiagnostic] = []
    for stage in stages:
        metrics = stage.metrics
        if metrics.visible_bounds is None:
            diagnostics.append(PlantDiagnostic(
                level="warning",
                code="empty_frame",
                message=f"Frame {stage.frame_index} (stage {stage.stage_index}) is completely transparent.",
                frame_index=stage.frame_index,
                stage_index=stage.stage_index,
            ))
        elif metrics.bottom_gap > 0:
            diagnostics.append(PlantDiagnostic(
                level="info",
                code="bottom_gap",
                message=(
                    f"Frame {stage.frame_index} (stage {stage.stage_index}) has {metrics.bottom_gap} transparent "
                    "row(s) at the bottom, which may make the plant look elevated above the ground."
                ),
                frame_index=stage.frame_index,
                stage_index=stage.stage_index,
                bottom_gap=metrics.bottom_gap,
            ))

        if metrics.semi_transparent_pixels > 0:
            diagnostics.append(PlantDiagnostic(
                level="warning",
                code="semi_transparent_pixels",
                message=(
                    f"Frame {stage.frame_index} (stage {stage.stage_index}) contains "
                    f"{metrics.semi_transparent_pixels} semi-transparent pixel(s); Minecraft cutout rendering "
                    "discards alpha < 0.1 and renders remaining pixels opaque."
                ),
                frame_index=stage.frame_index,
                stage_index=stage.stage_index,
                semi_transparent_pixels=metrics.semi_transparent_pixels,
                semi_transparent_samples=list(metrics.semi_transparent_samples),
            ))

    for index in range(1, len(stages)):
        previous = stages[index - 1]
        current = stages[index]
        if current.rgba_bytes == previous.rgba_bytes:
            diagnostics.append(PlantDiagnostic(
                level="info",
                code="duplicate_adjacent_stage",
                message=(
                    f"Frame {current.frame_index} (stage {current.stage_index}) has identical visible pixels "
                    f"to adjacent frame {previous.frame_index} (stage {previous.stage_index})."
                ),
                frame_index=current.frame_index,
                stage_index=current.stage_index,
                other_frame_index=previous.frame_index,
                other_stage_index=previous.stage_index,
            ))
    return tuple(diagnostics)


def _require_square_size(width: int, height: int, filename: str) -> int:
    if width <= 0 or height <= 0 or width != height:
        raise ToolError(
            f"Minecraft plant textures must use a square canvas, got {width}x{height} in '{filename}'."
        )
    check_region_budget(Region(width=width, height=height), MAX_REGION_PIXELS)
    return width


async def load_plant_source(
    filename: str,
    *,
    allow_png: bool,
    frame_index: int | None = None,
    tag_name: str = "",
    age_ranges: Sequence[Sequence[int]] | None = None,
    growth_property: str = "age",
) -> LoadedPlantSource:
    """Validate source format, resolve selected frames and age ranges, and read composited RGBA textures."""
    TEXTURE_FRAME_SELECTION.select({"frame_index": frame_index, "tag_name": tag_name})
    validate_growth_property(growth_property)

    if is_png_path(filename):
        if not allow_png:
            raise ToolError("export_minecraft_plant requires a native .aseprite or .ase project")
        if tag_name:
            raise ToolError("External PNG images do not have animation tags; omit tag_name")
        if frame_index is not None and frame_index != 1:
            raise ToolError("External PNG images only support frame_index=1")

        try:
            with Image.open(filename) as raw_image:
                raw_image.load()
                rgba_image = raw_image.convert("RGBA")
        except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
            raise ToolError(f"Could not read PNG image '{filename}': {exc}") from exc

        canvas_size = _require_square_size(rgba_image.width, rgba_image.height, filename)
        resolved_property, resolved_ranges = resolve_age_ranges([1], age_ranges, growth_property)
        rgba_bytes, metrics = analyze_stage_pixels(rgba_image)
        stages = (
            PlantStage(
                frame_index=1,
                stage_index=0,
                age_range=resolved_ranges[0],
                image=rgba_image,
                rgba_bytes=rgba_bytes,
                metrics=metrics,
            ),
        )
        return LoadedPlantSource(
            filename=filename,
            source_kind="png",
            canvas_size=canvas_size,
            growth_property=resolved_property,
            stages=stages,
            diagnostics=build_stage_diagnostics(stages),
        )

    if not is_native_project_path(filename):
        allowed = "a native .aseprite/.ase project or a single .png image" if allow_png else "a native .aseprite/.ase project"
        raise ToolError(f"Unsupported plant source '{filename}': provide {allowed}.")

    info = await read_sprite_info(filename)
    canvas_size = _require_square_size(info["width"], info["height"], filename)
    selected_frames = _select_native_frames(info, frame_index, tag_name)
    resolved_property, resolved_ranges = resolve_age_ranges(selected_frames, age_ranges, growth_property)

    stages_list: list[PlantStage] = []
    with tempfile.TemporaryDirectory(prefix="aseprite-plant-") as staging_dir:
        staging = Path(staging_dir)
        manifest = []
        outputs: list[Path] = []
        for stage_index, source_frame in enumerate(selected_frames):
            out_path = staging / f"stage-{stage_index}.png"
            outputs.append(out_path)
            manifest.append({"source": filename, "frame": source_frame, "path": str(out_path)})

        await run_operation("render_contact_frames", {"targets": manifest}, Literal[True])

        for stage_index, (source_frame, out_path, age_range) in enumerate(
            zip(selected_frames, outputs, resolved_ranges, strict=True)
        ):
            if not out_path.is_file():
                raise ToolError(f"Aseprite exited successfully but wrote no composite PNG for frame {source_frame}")
            try:
                with Image.open(out_path) as loaded:
                    loaded.load()
                    rgba_image = loaded.convert("RGBA")
            except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
                raise ToolError(f"Could not read rendered frame {source_frame}: {exc}") from exc
            if rgba_image.size != (canvas_size, canvas_size):
                raise ToolError(
                    f"Rendered frame {source_frame} dimensions {rgba_image.size} do not match canvas "
                    f"{canvas_size}x{canvas_size}"
                )
            rgba_bytes, metrics = analyze_stage_pixels(rgba_image)
            stages_list.append(PlantStage(
                frame_index=source_frame,
                stage_index=stage_index,
                age_range=age_range,
                image=rgba_image,
                rgba_bytes=rgba_bytes,
                metrics=metrics,
            ))

    stages = tuple(stages_list)
    return LoadedPlantSource(
        filename=filename,
        source_kind="native",
        canvas_size=canvas_size,
        growth_property=resolved_property,
        stages=stages,
        diagnostics=build_stage_diagnostics(stages),
    )
