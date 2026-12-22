"""Pure Python + Pillow orthographic 3D software renderer and review sheet layout for Minecraft plants."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
import math
from pathlib import Path
from typing import Literal

from PIL import Image, ImageDraw, UnidentifiedImageError
from mcp.server.mcpserver.exceptions import ToolError

from .minecraft_plant import (
    GroundBlock,
    LoadedPlantSource,
    PlantGround,
    PlantModel,
    PlantQuad,
    PlantStage,
    PlantView,
    Vec3,
    build_element_quads,
)
from .preview_render import (
    AUTO_PREVIEW_MAX_EDGE,
    AUTO_PREVIEW_MAX_PIXELS,
    _CHROME_BG,
    _CHROME_BORDER,
    _CHROME_HEADER,
    _CHROME_MUTED,
    _CHROME_TEXT,
    _checker_image,
    _draw_bitmap_text,
    _measure_bitmap_text,
)

GROUND_DEPTH = 6.0
SINGLE_WORLD_SPAN = 32.0
CLUSTER_GRID_SIZE = 3
CLUSTER_WORLD_WIDTH = 66.0
CLUSTER_WORLD_HEIGHT = 54.0

_VIEW_PANEL_BG = (38, 42, 50, 255)
_SOURCE_BORDER = (96, 104, 118, 255)
_SHEET_PAD = 8
_HEADER_HEIGHT = 18
_SUBHEADER_HEIGHT = 14
_ROW_LABEL_WIDTH = 56
_CANDIDATE_CELL_SIZES = (192, 160, 128, 96, 64)
_MIN_MULTI_STAGE_CELL = 128

_VIEW_LABELS: dict[PlantView, str] = {
    "isometric": "ISO",
    "front": "FRONT",
    "side": "SIDE",
    "top": "TOP",
}


@dataclass(frozen=True, slots=True)
class OrthoCamera:
    """Orthographic camera basis pointing `forward` from the scene toward the viewer."""

    right: Vec3
    up: Vec3
    forward: Vec3

    @classmethod
    def from_angles(cls, azimuth_deg: float, elevation_deg: float) -> OrthoCamera:
        az = math.radians(azimuth_deg)
        el = math.radians(elevation_deg)
        cos_az, sin_az = math.cos(az), math.sin(az)
        cos_el, sin_el = math.cos(el), math.sin(el)
        right = (cos_az, 0.0, -sin_az)
        forward = (sin_az * cos_el, sin_el, cos_az * cos_el)
        up = (-sin_az * sin_el, cos_el, -cos_az * sin_el)
        return cls(right=right, up=up, forward=forward)


# Azimuth 22.5 deg sits halfway between 0 deg (crop) and 45 deg (cross), giving both models
# identical foreshortening across intersecting planes with no edge-on vanishing faces.
VIEW_CAMERAS: dict[PlantView, OrthoCamera] = {
    "isometric": OrthoCamera.from_angles(22.5, 30.0),
    "front": OrthoCamera.from_angles(0.0, 0.0),
    "side": OrthoCamera.from_angles(90.0, 0.0),
    "top": OrthoCamera.from_angles(22.5, 70.0),
}


@dataclass(frozen=True, slots=True)
class GroundTextures:
    top: Image.Image
    side: Image.Image


@dataclass(frozen=True, slots=True)
class RenderedPreviewPage:
    """One composed review sheet (overview page or cluster sheet)."""

    kind: Literal["overview", "cluster"]
    image: Image.Image
    page: int | None
    stage_indices: tuple[int, ...]
    frame_indices: tuple[int, ...]
    cell_size: int


def _texture_bytes(image: Image.Image) -> tuple[bytes, int, int]:
    rgba = image if image.mode == "RGBA" else image.convert("RGBA")
    return rgba.tobytes(), rgba.width, rgba.height


def _pixel_hash(x: int, y: int, seed: int) -> int:
    value = ((x * 73856093) ^ (y * 19349663) ^ (seed * 83492791)) & 0xFFFFFFFF
    value = ((value >> 16) ^ value) * 0x45D9F3B & 0xFFFFFFFF
    return (value >> 16) ^ value


@lru_cache(maxsize=3)
def _builtin_ground_textures(kind: GroundBlock) -> GroundTextures:
    """Create original, low-distraction 16x16 placeholder ground textures (no vanilla assets)."""
    if kind == "grass_block":
        top_palette = (
            (108, 144, 84, 255),
            (102, 138, 79, 255),
            (114, 150, 90, 255),
            (97, 132, 75, 255),
        )
        dirt_palette = (
            (122, 93, 70, 255),
            (113, 85, 63, 255),
            (129, 99, 75, 255),
            (105, 78, 58, 255),
        )
        overhang = (3, 4, 3, 2, 3, 4, 3, 3, 2, 3, 4, 3, 3, 2, 3, 4)
        top_pixels: list[tuple[int, int, int, int]] = []
        side_pixels: list[tuple[int, int, int, int]] = []
        for y in range(16):
            for x in range(16):
                top_pixels.append(top_palette[_pixel_hash(x, y, 11) % len(top_palette)])
                if y < overhang[x]:
                    lip_idx = 3 if y == overhang[x] - 1 else (_pixel_hash(x, y, 17) % 3)
                    side_pixels.append(top_palette[lip_idx])
                else:
                    side_pixels.append(dirt_palette[_pixel_hash(x, y, 23) % len(dirt_palette)])
        top = Image.new("RGBA", (16, 16))
        side = Image.new("RGBA", (16, 16))
        top.putdata(top_pixels)
        side.putdata(side_pixels)
        return GroundTextures(top=top, side=side)

    if kind == "farmland":
        top_base = (
            (79, 56, 40, 255),
            (73, 51, 36, 255),
            (85, 61, 44, 255),
        )
        furrow = (62, 43, 30, 255)
        side_palette = (
            (113, 85, 63, 255),
            (105, 78, 58, 255),
            (121, 92, 69, 255),
        )
        top_pixels = []
        side_pixels = []
        for y in range(16):
            is_furrow = y in (2, 6, 10, 14)
            for x in range(16):
                top_pixels.append(furrow if is_furrow else top_base[_pixel_hash(x, y, 31) % len(top_base)])
                if y == 0:
                    side_pixels.append((70, 49, 34, 255))
                else:
                    side_pixels.append(side_palette[_pixel_hash(x, y, 37) % len(side_palette)])
        top = Image.new("RGBA", (16, 16))
        side = Image.new("RGBA", (16, 16))
        top.putdata(top_pixels)
        side.putdata(side_pixels)
        return GroundTextures(top=top, side=side)

    dirt_palette = (
        (122, 93, 70, 255),
        (113, 85, 63, 255),
        (129, 99, 75, 255),
        (105, 78, 58, 255),
    )
    dirt_pixels = [
        dirt_palette[_pixel_hash(x, y, 43) % len(dirt_palette)]
        for y in range(16)
        for x in range(16)
    ]
    dirt = Image.new("RGBA", (16, 16))
    dirt.putdata(dirt_pixels)
    return GroundTextures(top=dirt, side=dirt)


def _find_resource_texture(resource_root: Path, candidates: Sequence[str]) -> Path | None:
    search_dirs = (
        resource_root / "assets" / "minecraft" / "textures" / "block",
        resource_root / "textures" / "block",
        resource_root,
    )
    for directory in search_dirs:
        for name in candidates:
            path = directory / name
            if path.is_file():
                return path
    return None


def _open_ground_png(path: Path) -> Image.Image:
    try:
        with Image.open(path) as loaded:
            loaded.load()
            return loaded.convert("RGBA")
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise ToolError(f"Could not read ground texture '{path}': {exc}") from exc


def load_ground_textures(kind: GroundBlock, resource_root: Path | None) -> GroundTextures:
    """Resolve ground block textures from an explicit resource_root or built-in placeholders."""
    if resource_root is None:
        return _builtin_ground_textures(kind)

    if kind == "grass_block":
        top_path = _find_resource_texture(resource_root, ("grass_block_top.png",))
        side_path = _find_resource_texture(resource_root, ("grass_block_side.png",))
        if top_path is None or side_path is None:
            missing = [
                name for name, found in (
                    ("grass_block_top.png", top_path),
                    ("grass_block_side.png", side_path),
                )
                if found is None
            ]
            raise ToolError(
                f"Could not find required grass_block texture(s) ({', '.join(missing)}) under "
                f"resource_root '{resource_root}'."
            )
        return GroundTextures(top=_open_ground_png(top_path), side=_open_ground_png(side_path))

    if kind == "farmland":
        top_path = _find_resource_texture(resource_root, ("farmland_moist.png", "farmland.png"))
        if top_path is None:
            raise ToolError(
                f"Could not find required farmland texture (farmland_moist.png or farmland.png) under "
                f"resource_root '{resource_root}'."
            )
        side_path = _find_resource_texture(resource_root, ("dirt.png",))
        top_img = _open_ground_png(top_path)
        side_img = _open_ground_png(side_path) if side_path is not None else top_img
        return GroundTextures(top=top_img, side=side_img)

    dirt_path = _find_resource_texture(resource_root, ("dirt.png",))
    if dirt_path is None:
        raise ToolError(
            f"Could not find required dirt texture (dirt.png) under resource_root '{resource_root}'."
        )
    dirt_img = _open_ground_png(dirt_path)
    return GroundTextures(top=dirt_img, side=dirt_img)


def resolve_ground_kind(ground: PlantGround, model: PlantModel) -> GroundBlock | None:
    if ground == "none":
        return None
    if ground == "auto":
        return model.default_ground
    return ground


def _face_shade_factor(normal: Vec3, shade: bool) -> float:
    if not shade:
        return 1.0
    nx, ny, nz = normal
    if ny > 0.5:
        return 1.0
    if ny < -0.5:
        return 0.5
    if abs(nz) >= abs(nx):
        return 0.8
    return 0.6


def _translate_quad(quad: PlantQuad, dx: float, dy: float, dz: float) -> PlantQuad:
    v0, v1, v2, v3 = quad.vertices
    return PlantQuad(
        vertices=(
            (v0[0] + dx, v0[1] + dy, v0[2] + dz),
            (v1[0] + dx, v1[1] + dy, v1[2] + dz),
            (v2[0] + dx, v2[1] + dy, v2[2] + dz),
            (v3[0] + dx, v3[1] + dy, v3[2] + dz),
        ),
        uvs=quad.uvs,
        normal=quad.normal,
        shade=quad.shade,
    )


def _ground_slab_quads(
    base_y: float,
    grid_size: int,
    textures: GroundTextures,
) -> list[tuple[PlantQuad, tuple[bytes, int, int]]]:
    top_tex = _texture_bytes(textures.top)
    side_tex = _texture_bytes(textures.side)
    y0 = base_y - GROUND_DEPTH
    y1 = base_y
    extent = grid_size * 16.0
    quads: list[tuple[PlantQuad, tuple[bytes, int, int]]] = []

    for gz in range(grid_size):
        z0 = gz * 16.0
        z1 = z0 + 16.0
        for gx in range(grid_size):
            x0 = gx * 16.0
            x1 = x0 + 16.0
            for quad in build_element_quads((x0, y0, z0), (x1, y1, z1), {"up": (0.0, 0.0, 16.0, 16.0)}, shade=True):
                quads.append((quad, top_tex))

    for index in range(grid_size):
        span0 = index * 16.0
        span1 = span0 + 16.0
        for quad in build_element_quads(
            (span0, y0, extent),
            (span1, y1, extent),
            {"south": (0.0, 0.0, 16.0, GROUND_DEPTH)},
            shade=True,
        ):
            quads.append((quad, side_tex))
        for quad in build_element_quads(
            (span0, y0, 0.0),
            (span1, y1, 0.0),
            {"north": (0.0, 0.0, 16.0, GROUND_DEPTH)},
            shade=True,
        ):
            quads.append((quad, side_tex))
        for quad in build_element_quads(
            (extent, y0, span0),
            (extent, y1, span1),
            {"east": (0.0, 0.0, 16.0, GROUND_DEPTH)},
            shade=True,
        ):
            quads.append((quad, side_tex))
        for quad in build_element_quads(
            (0.0, y0, span0),
            (0.0, y1, span1),
            {"west": (0.0, 0.0, 16.0, GROUND_DEPTH)},
            shade=True,
        ):
            quads.append((quad, side_tex))

    return quads


def _rasterize_triangle(
    buf: bytearray,
    zbuf: list[float],
    width: int,
    height: int,
    p0: tuple[float, float, float, float, float],
    p1: tuple[float, float, float, float, float],
    p2: tuple[float, float, float, float, float],
    tex_bytes: bytes,
    tex_w: int,
    tex_h: int,
    alpha_cutoff_byte: int,
    shade_factor: float,
) -> None:
    x0, y0, z0, u0, v0 = p0
    x1, y1, z1, u1, v1 = p1
    x2, y2, z2, u2, v2 = p2

    area = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
    if abs(area) < 1e-9:
        return

    min_x = max(0, int(math.floor(min(x0, x1, x2))))
    max_x = min(width - 1, int(math.ceil(max(x0, x1, x2))) - 1)
    min_y = max(0, int(math.floor(min(y0, y1, y2))))
    max_y = min(height - 1, int(math.ceil(max(y0, y1, y2))) - 1)
    if min_x > max_x or min_y > max_y:
        return

    inv_area = 1.0 / area
    dw0_dx = (y1 - y2) * inv_area
    dw1_dx = (y2 - y0) * inv_area
    dw2_dx = (y0 - y1) * inv_area
    dw0_dy = (x2 - x1) * inv_area
    dw1_dy = (x0 - x2) * inv_area
    dw2_dy = (x1 - x0) * inv_area

    start_x = min_x + 0.5
    start_y = min_y + 0.5
    row_w0 = ((x2 - x1) * (start_y - y1) - (y2 - y1) * (start_x - x1)) * inv_area
    row_w1 = ((x0 - x2) * (start_y - y2) - (y0 - y2) * (start_x - x2)) * inv_area
    row_w2 = ((x1 - x0) * (start_y - y0) - (y1 - y0) * (start_x - x0)) * inv_area

    eps = -1e-6
    apply_shade = shade_factor < 0.9999
    floor = math.floor

    for py in range(min_y, max_y + 1):
        w0 = row_w0
        w1 = row_w1
        w2 = row_w2
        row_index = py * width
        for px in range(min_x, max_x + 1):
            if w0 >= eps and w1 >= eps and w2 >= eps:
                z = w0 * z0 + w1 * z1 + w2 * z2
                idx = row_index + px
                if z > zbuf[idx]:
                    u = w0 * u0 + w1 * u1 + w2 * u2
                    v = w0 * v0 + w1 * v1 + w2 * v2
                    tx = floor(u * tex_w)
                    if tx < 0:
                        tx = 0
                    elif tx >= tex_w:
                        tx = tex_w - 1
                    ty = floor(v * tex_h)
                    if ty < 0:
                        ty = 0
                    elif ty >= tex_h:
                        ty = tex_h - 1
                    tex_offset = (ty * tex_w + tx) * 4
                    alpha = tex_bytes[tex_offset + 3]
                    if alpha >= alpha_cutoff_byte:
                        zbuf[idx] = z
                        r = tex_bytes[tex_offset]
                        g = tex_bytes[tex_offset + 1]
                        b = tex_bytes[tex_offset + 2]
                        if apply_shade:
                            r = int(r * shade_factor + 0.5)
                            g = int(g * shade_factor + 0.5)
                            b = int(b * shade_factor + 0.5)
                        out_offset = idx * 4
                        buf[out_offset] = r
                        buf[out_offset + 1] = g
                        buf[out_offset + 2] = b
                        buf[out_offset + 3] = 255
            w0 += dw0_dx
            w1 += dw1_dx
            w2 += dw2_dx
        row_w0 += dw0_dy
        row_w1 += dw1_dy
        row_w2 += dw2_dy


def render_quad_scene(
    quad_items: Sequence[tuple[PlantQuad, tuple[bytes, int, int]]],
    *,
    camera: OrthoCamera,
    target: Vec3,
    width: int,
    height: int,
    px_per_unit: float,
    alpha_cutoff: float,
    background: tuple[int, int, int, int] = _VIEW_PANEL_BG,
) -> Image.Image:
    """Rasterize textured quads with orthographic projection, backface culling, cutout alpha, and Z-buffer."""
    total_pixels = width * height
    buf = bytearray(bytes(background) * total_pixels)
    zbuf = [-math.inf] * total_pixels

    tx, ty, tz = target
    rx, ry, rz = camera.right
    ux, uy, uz = camera.up
    fx, fy, fz = camera.forward
    half_w = width * 0.5
    half_h = height * 0.5
    alpha_cutoff_byte = math.ceil(alpha_cutoff * 255.0)

    for quad, (tex_bytes, tex_w, tex_h) in quad_items:
        nx, ny, nz = quad.normal
        if nx * fx + ny * fy + nz * fz <= 1e-6:
            continue

        shade_factor = _face_shade_factor(quad.normal, quad.shade)
        projected: list[tuple[float, float, float, float, float]] = []
        for (vx, vy, vz), (u, v) in zip(quad.vertices, quad.uvs, strict=True):
            dx = vx - tx
            dy = vy - ty
            dz = vz - tz
            sx = half_w + (dx * rx + dy * ry + dz * rz) * px_per_unit
            sy = half_h - (dx * ux + dy * uy + dz * uz) * px_per_unit
            sz = dx * fx + dy * fy + dz * fz
            projected.append((sx, sy, sz, u, v))

        _rasterize_triangle(
            buf, zbuf, width, height,
            projected[0], projected[1], projected[2],
            tex_bytes, tex_w, tex_h, alpha_cutoff_byte, shade_factor,
        )
        _rasterize_triangle(
            buf, zbuf, width, height,
            projected[0], projected[2], projected[3],
            tex_bytes, tex_w, tex_h, alpha_cutoff_byte, shade_factor,
        )

    return Image.frombytes("RGBA", (width, height), bytes(buf))


def render_single_plant_view(
    stage_image: Image.Image,
    model: PlantModel,
    view: PlantView,
    *,
    cell_size: int,
    ground_textures: GroundTextures | None,
) -> Image.Image:
    """Render one single-block plant model from one orthographic view at uniform world scale."""
    quad_items: list[tuple[PlantQuad, tuple[bytes, int, int]]] = []
    if ground_textures is not None:
        quad_items.extend(_ground_slab_quads(model.base_y, 1, ground_textures))

    plant_tex = _texture_bytes(stage_image)
    for quad in model.quads:
        quad_items.append((quad, plant_tex))

    target = (8.0, model.base_y + 5.0, 8.0)
    px_per_unit = cell_size / SINGLE_WORLD_SPAN
    return render_quad_scene(
        quad_items,
        camera=VIEW_CAMERAS[view],
        target=target,
        width=cell_size,
        height=cell_size,
        px_per_unit=px_per_unit,
        alpha_cutoff=model.alpha_cutoff,
    )


def render_cluster_panel(
    stage_image: Image.Image,
    model: PlantModel,
    *,
    width: int,
    height: int,
    ground_textures: GroundTextures | None,
) -> Image.Image:
    """Render a 3x3 cluster of identical plants on a tiled ground patch to judge density and overlap."""
    quad_items: list[tuple[PlantQuad, tuple[bytes, int, int]]] = []
    if ground_textures is not None:
        quad_items.extend(_ground_slab_quads(model.base_y, CLUSTER_GRID_SIZE, ground_textures))

    plant_tex = _texture_bytes(stage_image)
    for gz in range(CLUSTER_GRID_SIZE):
        dz = gz * 16.0
        for gx in range(CLUSTER_GRID_SIZE):
            dx = gx * 16.0
            for quad in model.quads:
                quad_items.append((_translate_quad(quad, dx, 0.0, dz), plant_tex))

    center = CLUSTER_GRID_SIZE * 8.0
    target = (center, model.base_y + 5.0, center)
    px_per_unit = min(width / CLUSTER_WORLD_WIDTH, height / CLUSTER_WORLD_HEIGHT)
    return render_quad_scene(
        quad_items,
        camera=VIEW_CAMERAS["isometric"],
        target=target,
        width=width,
        height=height,
        px_per_unit=px_per_unit,
        alpha_cutoff=model.alpha_cutoff,
    )


def _render_source_panel(image: Image.Image, width: int, height: int) -> Image.Image:
    """Render the 2D source texture with true alpha over checker, keeping canvas bounds intact."""
    panel = Image.new("RGBA", (width, height), _VIEW_PANEL_BG)
    inner_edge = max(1, min(width, height) - 8)
    src_edge = image.width
    if src_edge <= inner_edge:
        scale = inner_edge // src_edge
        display_edge = src_edge * scale
        checker_tile = max(4, scale // 2)
    else:
        display_edge = inner_edge
        checker_tile = 4

    resized = image.resize((display_edge, display_edge), Image.Resampling.NEAREST)
    composited = Image.alpha_composite(_checker_image(display_edge, display_edge, checker_tile), resized)
    left = (width - display_edge) // 2
    top = (height - display_edge) // 2
    panel.paste(composited, (left, top))
    draw = ImageDraw.Draw(panel)
    draw.rectangle(
        (left - 1, top - 1, left + display_edge, top + display_edge),
        outline=_SOURCE_BORDER,
    )
    return panel


def _draw_scaled_label(
    sheet: Image.Image,
    x: int,
    y: int,
    width: int,
    height: int,
    text: str,
    color: tuple[int, int, int, int],
    *,
    scale: int = 1,
    align: Literal["center", "left"] = "center",
) -> None:
    if not text:
        return
    upper = text.upper()
    max_text_w = max(3, (width - 6) // scale)
    raw_w = _measure_bitmap_text(upper)
    if raw_w > max_text_w:
        max_chars = (max_text_w + 1) // 4
        upper = upper[: max(1, max_chars - 1)] + "." if max_chars >= 2 else upper[:1]
        raw_w = _measure_bitmap_text(upper)

    if scale == 1:
        tx = x + (width - raw_w) // 2 if align == "center" else x + 3
        ty = y + (height - 5) // 2
        _draw_bitmap_text(sheet, tx, ty, upper, color)
        return

    glyph_img = Image.new("RGBA", (max(1, raw_w), 5), (0, 0, 0, 0))
    _draw_bitmap_text(glyph_img, 0, 0, upper, color)
    enlarged = glyph_img.resize((glyph_img.width * scale, 5 * scale), Image.Resampling.NEAREST)
    tx = x + (width - enlarged.width) // 2 if align == "center" else x + 4
    ty = y + (height - enlarged.height) // 2
    sheet.alpha_composite(enlarged, (tx, ty))


def _stage_column_header(stage: PlantStage, growth_property: str | None) -> str:
    if stage.age_range is None or growth_property is None:
        return f"F{stage.frame_index}"
    lo, hi = stage.age_range
    age_text = f"{lo}" if lo == hi else f"{lo}-{hi}"
    return f"F{stage.frame_index} S{stage.stage_index} A{age_text}"


def _fits_budget(width: int, height: int) -> bool:
    return max(width, height) <= AUTO_PREVIEW_MAX_EDGE and width * height <= AUTO_PREVIEW_MAX_PIXELS


def _single_stage_sheet_size(num_models: int, num_views: int, cell_size: int) -> tuple[int, int]:
    total_cols = 1 + num_views
    width = (
        _SHEET_PAD
        + _ROW_LABEL_WIDTH
        + _SHEET_PAD
        + total_cols * (cell_size + 2 + _SHEET_PAD)
    )
    height = (
        _SHEET_PAD
        + _HEADER_HEIGHT
        + _SHEET_PAD
        + _SUBHEADER_HEIGHT
        + 2
        + num_models * (cell_size + 2 + _SHEET_PAD)
    )
    return width, height


def _multi_stage_sheet_size(num_stages: int, num_rows: int, cell_size: int) -> tuple[int, int]:
    width = (
        _SHEET_PAD
        + _ROW_LABEL_WIDTH
        + _SHEET_PAD
        + num_stages * (cell_size + 2 + _SHEET_PAD)
    )
    height = (
        _SHEET_PAD
        + _HEADER_HEIGHT
        + _SHEET_PAD
        + _SUBHEADER_HEIGHT
        + 2
        + num_rows * (cell_size + 2 + _SHEET_PAD)
    )
    return width, height


def _render_single_stage_overview(
    source: LoadedPlantSource,
    models: Sequence[PlantModel],
    views: Sequence[PlantView],
    ground_by_model: dict[str, GroundTextures | None],
    minecraft_version: str,
) -> RenderedPreviewPage:
    stage = source.stages[0]
    cell_size = next(
        (
            candidate
            for candidate in _CANDIDATE_CELL_SIZES
            if _fits_budget(*_single_stage_sheet_size(len(models), len(views), candidate))
        ),
        64,
    )
    width, height = _single_stage_sheet_size(len(models), len(views), cell_size)
    sheet = Image.new("RGBA", (width, height), _CHROME_BG)
    draw = ImageDraw.Draw(sheet)

    title_parts = [f"MC {minecraft_version}", f"{source.canvas_size}X{source.canvas_size}", _stage_column_header(stage, source.growth_property)]
    if source.growth_property is not None and stage.age_range is not None:
        lo, hi = stage.age_range
        age_span = f"{lo}" if lo == hi else f"{lo}-{hi}"
        title_parts[-1] = f"F{stage.frame_index} S{stage.stage_index} {source.growth_property.upper()} {age_span}"
    draw.rectangle((_SHEET_PAD, _SHEET_PAD, width - _SHEET_PAD - 1, _SHEET_PAD + _HEADER_HEIGHT - 1), fill=_CHROME_HEADER)
    _draw_scaled_label(
        sheet, _SHEET_PAD, _SHEET_PAD, width - 2 * _SHEET_PAD, _HEADER_HEIGHT,
        "  ".join(title_parts), _CHROME_TEXT, scale=2, align="left",
    )

    col_pitch = cell_size + 2 + _SHEET_PAD
    row_pitch = cell_size + 2 + _SHEET_PAD
    grid_left = _SHEET_PAD + _ROW_LABEL_WIDTH + _SHEET_PAD
    subheader_y = _SHEET_PAD + _HEADER_HEIGHT + _SHEET_PAD
    grid_top = subheader_y + _SUBHEADER_HEIGHT + 2

    column_headers = ["SOURCE", *(_VIEW_LABELS[view] for view in views)]
    for col_index, header in enumerate(column_headers):
        cx = grid_left + col_index * col_pitch
        draw.rectangle((cx, subheader_y, cx + cell_size + 1, subheader_y + _SUBHEADER_HEIGHT - 1), fill=_CHROME_HEADER)
        _draw_scaled_label(sheet, cx, subheader_y, cell_size + 2, _SUBHEADER_HEIGHT, header, _CHROME_TEXT)

    # Share one tall source panel spanning all model rows on the left.
    source_height = len(models) * cell_size + (len(models) - 1) * (2 + _SHEET_PAD)
    draw.rectangle(
        (grid_left, grid_top, grid_left + cell_size + 1, grid_top + source_height + 1),
        fill=_VIEW_PANEL_BG,
        outline=_CHROME_BORDER,
    )
    source_panel = _render_source_panel(stage.image, cell_size, source_height)
    sheet.paste(source_panel, (grid_left + 1, grid_top + 1))

    for row_index, model in enumerate(models):
        ry = grid_top + row_index * row_pitch
        draw.rectangle(
            (_SHEET_PAD, ry, _SHEET_PAD + _ROW_LABEL_WIDTH - 1, ry + cell_size + 1),
            fill=_CHROME_HEADER,
            outline=_CHROME_BORDER,
        )
        _draw_scaled_label(sheet, _SHEET_PAD, ry, _ROW_LABEL_WIDTH, cell_size + 2, model.name.upper(), _CHROME_TEXT, scale=2)

        ground_textures = ground_by_model[model.name]
        cx = grid_left + col_pitch
        for view in views:
            rendered = render_single_plant_view(
                stage.image,
                model,
                view,
                cell_size=cell_size,
                ground_textures=ground_textures,
            )
            draw.rectangle((cx, ry, cx + cell_size + 1, ry + cell_size + 1), outline=_CHROME_BORDER)
            sheet.paste(rendered, (cx + 1, ry + 1))
            cx += col_pitch

    return RenderedPreviewPage(
        kind="overview",
        image=sheet,
        page=1,
        stage_indices=(stage.stage_index,),
        frame_indices=(stage.frame_index,),
        cell_size=cell_size,
    )


def _plan_multi_stage_pages(num_stages: int, num_rows: int) -> tuple[int, int]:
    """Choose one consistent cell size and stages-per-page across all pages."""
    vertically_valid = [
        candidate
        for candidate in _CANDIDATE_CELL_SIZES
        if _fits_budget(*_multi_stage_sheet_size(1, num_rows, candidate))
    ]
    if not vertically_valid:
        return 64, 1

    max_cell = vertically_valid[0]
    preferred_floor = min(max_cell, _MIN_MULTI_STAGE_CELL)

    # Prefer fitting every stage on one page if a legible cell size (>= 128px) fits.
    for candidate in vertically_valid:
        if candidate < preferred_floor:
            break
        if _fits_budget(*_multi_stage_sheet_size(num_stages, num_rows, candidate)):
            return candidate, num_stages

    # Otherwise keep the legible floor cell size and paginate stages evenly in order.
    cell_size = preferred_floor
    per_page = 1
    for count in range(num_stages, 0, -1):
        if _fits_budget(*_multi_stage_sheet_size(count, num_rows, cell_size)):
            per_page = count
            break
    return cell_size, per_page


@dataclass(frozen=True, slots=True)
class _OverviewRow:
    label: str
    model: PlantModel | None = None
    view: PlantView | None = None


def _render_multi_stage_overviews(
    source: LoadedPlantSource,
    models: Sequence[PlantModel],
    views: Sequence[PlantView],
    ground_by_model: dict[str, GroundTextures | None],
    minecraft_version: str,
) -> list[RenderedPreviewPage]:
    row_specs: list[_OverviewRow] = [_OverviewRow("SOURCE")]
    for model in models:
        for view in views:
            label = model.name.upper() if len(views) == 1 else f"{model.name.upper()} {_VIEW_LABELS[view]}"
            row_specs.append(_OverviewRow(label, model, view))

    cell_size, stages_per_page = _plan_multi_stage_pages(len(source.stages), len(row_specs))
    chunks = [
        source.stages[offset : offset + stages_per_page]
        for offset in range(0, len(source.stages), stages_per_page)
    ]
    total_pages = len(chunks)
    pages: list[RenderedPreviewPage] = []

    for page_number, chunk in enumerate(chunks, 1):
        width, height = _multi_stage_sheet_size(len(chunk), len(row_specs), cell_size)
        sheet = Image.new("RGBA", (width, height), _CHROME_BG)
        draw = ImageDraw.Draw(sheet)

        title_parts = [f"MC {minecraft_version}", f"{source.canvas_size}X{source.canvas_size}"]
        if source.growth_property is not None:
            title_parts.append(f"PROP:{source.growth_property.upper()}")
        if total_pages > 1:
            title_parts.append(f"PAGE {page_number}/{total_pages}")
        draw.rectangle(
            (_SHEET_PAD, _SHEET_PAD, width - _SHEET_PAD - 1, _SHEET_PAD + _HEADER_HEIGHT - 1),
            fill=_CHROME_HEADER,
        )
        _draw_scaled_label(
            sheet, _SHEET_PAD, _SHEET_PAD, width - 2 * _SHEET_PAD, _HEADER_HEIGHT,
            "  ".join(title_parts), _CHROME_TEXT, scale=2, align="left",
        )

        col_pitch = cell_size + 2 + _SHEET_PAD
        row_pitch = cell_size + 2 + _SHEET_PAD
        grid_left = _SHEET_PAD + _ROW_LABEL_WIDTH + _SHEET_PAD
        subheader_y = _SHEET_PAD + _HEADER_HEIGHT + _SHEET_PAD
        grid_top = subheader_y + _SUBHEADER_HEIGHT + 2

        for col_index, stage in enumerate(chunk):
            cx = grid_left + col_index * col_pitch
            draw.rectangle(
                (cx, subheader_y, cx + cell_size + 1, subheader_y + _SUBHEADER_HEIGHT - 1),
                fill=_CHROME_HEADER,
            )
            header = _stage_column_header(stage, source.growth_property)
            _draw_scaled_label(sheet, cx, subheader_y, cell_size + 2, _SUBHEADER_HEIGHT, header, _CHROME_TEXT)

        ry = grid_top
        for row in row_specs:
            draw.rectangle(
                (_SHEET_PAD, ry, _SHEET_PAD + _ROW_LABEL_WIDTH - 1, ry + cell_size + 1),
                fill=_CHROME_HEADER,
                outline=_CHROME_BORDER,
            )
            label_scale = 2 if _measure_bitmap_text(row.label) * 2 <= _ROW_LABEL_WIDTH - 6 else 1
            _draw_scaled_label(
                sheet, _SHEET_PAD, ry, _ROW_LABEL_WIDTH, cell_size + 2,
                row.label, _CHROME_TEXT if label_scale == 2 else _CHROME_MUTED, scale=label_scale,
            )

            for col_index, stage in enumerate(chunk):
                cx = grid_left + col_index * col_pitch
                if row.model is None or row.view is None:
                    panel = _render_source_panel(stage.image, cell_size, cell_size)
                else:
                    panel = render_single_plant_view(
                        stage.image,
                        row.model,
                        row.view,
                        cell_size=cell_size,
                        ground_textures=ground_by_model[row.model.name],
                    )
                draw.rectangle((cx, ry, cx + cell_size + 1, ry + cell_size + 1), outline=_CHROME_BORDER)
                sheet.paste(panel, (cx + 1, ry + 1))
            ry += row_pitch

        pages.append(RenderedPreviewPage(
            kind="overview",
            image=sheet,
            page=page_number,
            stage_indices=tuple(stage.stage_index for stage in chunk),
            frame_indices=tuple(stage.frame_index for stage in chunk),
            cell_size=cell_size,
        ))
    return pages


def _render_cluster_sheet(
    stage: PlantStage,
    models: Sequence[PlantModel],
    ground_by_model: dict[str, GroundTextures | None],
    minecraft_version: str,
    growth_property: str | None,
) -> RenderedPreviewPage:
    panel_w = 396 if len(models) > 1 else 440
    panel_h = 324 if len(models) > 1 else 360
    width = _SHEET_PAD + len(models) * (panel_w + 2 + _SHEET_PAD)
    height = _SHEET_PAD + _HEADER_HEIGHT + _SHEET_PAD + _SUBHEADER_HEIGHT + 2 + panel_h + 2 + _SHEET_PAD

    sheet = Image.new("RGBA", (width, height), _CHROME_BG)
    draw = ImageDraw.Draw(sheet)

    stage_label = _stage_column_header(stage, growth_property)
    title = f"CLUSTER {CLUSTER_GRID_SIZE}X{CLUSTER_GRID_SIZE}  MC {minecraft_version}  {stage_label}"
    draw.rectangle(
        (_SHEET_PAD, _SHEET_PAD, width - _SHEET_PAD - 1, _SHEET_PAD + _HEADER_HEIGHT - 1),
        fill=_CHROME_HEADER,
    )
    _draw_scaled_label(
        sheet, _SHEET_PAD, _SHEET_PAD, width - 2 * _SHEET_PAD, _HEADER_HEIGHT,
        title, _CHROME_TEXT, scale=2, align="left",
    )

    subheader_y = _SHEET_PAD + _HEADER_HEIGHT + _SHEET_PAD
    panel_y = subheader_y + _SUBHEADER_HEIGHT + 2
    for index, model in enumerate(models):
        px = _SHEET_PAD + index * (panel_w + 2 + _SHEET_PAD)
        draw.rectangle((px, subheader_y, px + panel_w + 1, subheader_y + _SUBHEADER_HEIGHT - 1), fill=_CHROME_HEADER)
        _draw_scaled_label(
            sheet, px, subheader_y, panel_w + 2, _SUBHEADER_HEIGHT,
            f"{model.name.upper()} {CLUSTER_GRID_SIZE}X{CLUSTER_GRID_SIZE}", _CHROME_TEXT,
        )
        rendered = render_cluster_panel(
            stage.image,
            model,
            width=panel_w,
            height=panel_h,
            ground_textures=ground_by_model[model.name],
        )
        draw.rectangle((px, panel_y, px + panel_w + 1, panel_y + panel_h + 1), outline=_CHROME_BORDER)
        sheet.paste(rendered, (px + 1, panel_y + 1))

    return RenderedPreviewPage(
        kind="cluster",
        image=sheet,
        page=None,
        stage_indices=(stage.stage_index,),
        frame_indices=(stage.frame_index,),
        cell_size=panel_w,
    )


def render_plant_review_sheets(
    source: LoadedPlantSource,
    models: Sequence[PlantModel],
    views: Sequence[PlantView],
    *,
    ground: PlantGround,
    cluster: bool,
    cluster_stage: PlantStage | None,
    resource_root: Path | None,
    minecraft_version: str,
) -> list[RenderedPreviewPage]:
    """Render overview sheet(s) and an optional separate cluster preview sheet."""
    ground_by_model: dict[str, GroundTextures | None] = {}
    for model in models:
        kind = resolve_ground_kind(ground, model)
        ground_by_model[model.name] = load_ground_textures(kind, resource_root) if kind is not None else None

    if len(source.stages) == 1:
        pages: list[RenderedPreviewPage] = [
            _render_single_stage_overview(source, models, views, ground_by_model, minecraft_version)
        ]
    else:
        pages = _render_multi_stage_overviews(source, models, views, ground_by_model, minecraft_version)

    if cluster:
        selected_cluster = source.stages[-1] if cluster_stage is None else cluster_stage
        pages.append(_render_cluster_sheet(
            selected_cluster,
            models,
            ground_by_model,
            minecraft_version,
            source.growth_property,
        ))
    return pages
