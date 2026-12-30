"""Orthographic nearest-neighbor rasterization of Minecraft model quads."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math
from typing import Literal

from PIL import Image

from ..sheets import BACKGROUND_PRESETS
from .geometry import FaceDirection, HorizontalFacing, Quad, Vec3

TexturedQuad = tuple[Quad, tuple[bytes, int, int]]
PANEL_BG = BACKGROUND_PRESETS["dark"]
FACE_CAMERAS: dict[FaceDirection, tuple[float, float]] = {
    "south": (0, 0), "north": (180, 0), "east": (90, 0), "west": (-90, 0),
    "up": (0, 90), "down": (0, -90),
}
CornerView = Literal[
    "se_above", "sw_above", "ne_above", "nw_above",
    "se_below", "sw_below", "ne_below", "nw_below",
]
FrontRelativeView = Literal["front", "front_left_3q", "front_right_3q"]
ModelView = FaceDirection | CornerView | FrontRelativeView
_FRONT_RELATIVE_ANGLES: dict[FrontRelativeView, tuple[str, float, float]] = {
    "front": ("Front", 0.0, 0.0),
    "front_left_3q": ("Front-Left 3/4", -22.0, 18.0),
    "front_right_3q": ("Front-Right 3/4", 22.0, 18.0),
}
_FACING_SHORT: dict[HorizontalFacing, str] = {
    "north": "N", "south": "S", "east": "E", "west": "W",
}


def resolve_front_relative_camera(
    view: FrontRelativeView, front_facing: HorizontalFacing,
) -> tuple[str, tuple[float, float]]:
    """Compute a front-facing or gentle 3/4 camera anchored to the model's front_facing."""
    title, delta_az, elevation = _FRONT_RELATIVE_ANGLES[view]
    base_az, _ = FACE_CAMERAS[front_facing]
    azimuth = ((base_az + delta_az + 180.0) % 360.0) - 180.0
    return f"{title} ({_FACING_SHORT[front_facing]})", (azimuth, elevation)
CORNER_CAMERAS: dict[CornerView, tuple[str, tuple[float, float]]] = {
    "se_above": ("SE / above", (45.0, 35.264)),
    "sw_above": ("SW / above", (-45.0, 35.264)),
    "ne_above": ("NE / above", (135.0, 35.264)),
    "nw_above": ("NW / above", (-135.0, 35.264)),
    "se_below": ("SE / below", (45.0, -35.264)),
    "sw_below": ("SW / below", (-45.0, -35.264)),
    "ne_below": ("NE / below", (135.0, -35.264)),
    "nw_below": ("NW / below", (-135.0, -35.264)),
}
DEFAULT_MODEL_CORNERS: tuple[CornerView, ...] = ("se_above", "nw_below")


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


def texture_bytes(image: Image.Image) -> tuple[bytes, int, int]:
    rgba = image if image.mode == "RGBA" else image.convert("RGBA")
    return rgba.tobytes(), rgba.width, rgba.height


def _shade_table(factor: float) -> bytes:
    return bytes(int(channel * factor + 0.5) for channel in range(256))


_BOTTOM_SHADE = _shade_table(0.5)
_NORTH_SOUTH_SHADE = _shade_table(0.8)
_EAST_WEST_SHADE = _shade_table(0.6)


def _face_shade(normal: Vec3, shade: bool) -> bytes | None:
    nx, ny, nz = normal
    if not shade or ny > 0.5:
        return None
    if ny < -0.5:
        return _BOTTOM_SHADE
    if abs(nz) >= abs(nx):
        return _NORTH_SOUTH_SHADE
    return _EAST_WEST_SHADE


def translate_quad(quad: Quad, dx: float, dy: float, dz: float) -> Quad:
    v0, v1, v2, v3 = quad.vertices
    return Quad(
        vertices=(
            (v0[0] + dx, v0[1] + dy, v0[2] + dz),
            (v1[0] + dx, v1[1] + dy, v1[2] + dz),
            (v2[0] + dx, v2[1] + dy, v2[2] + dz),
            (v3[0] + dx, v3[1] + dy, v3[2] + dz),
        ),
        direction=quad.direction,
        uvs=quad.uvs,
        normal=quad.normal,
        shade=quad.shade,
    )


def _over(buf: bytearray, index: int, r: int, g: int, b: int, alpha: int) -> None:
    """Porter-Duff source over, with straight RGBA on both sides."""
    source = alpha * 255
    dest = buf[index + 3] * (255 - alpha)
    total = source + dest
    for channel, value in enumerate((r, g, b)):
        buf[index + channel] = (source * value + dest * buf[index + channel] + total // 2) // total
    buf[index + 3] = (total + 127) // 255


def _edge_threshold(dx: float, dy: float) -> float:
    # Give a shared edge to exactly one triangle, including a quad's diagonal.
    inclusive = dy > 1e-9 or (abs(dy) <= 1e-9 and dx < 0)
    return -1e-9 if inclusive else 1e-9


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
    shade: bytes | None,
    translucent: bool,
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

    edge0 = _edge_threshold(x2 - x1, y2 - y1)
    edge1 = _edge_threshold(x0 - x2, y0 - y2)
    edge2 = _edge_threshold(x1 - x0, y1 - y0)
    floor = math.floor

    for py in range(min_y, max_y + 1):
        w0 = row_w0
        w1 = row_w1
        w2 = row_w2
        row_index = py * width
        for px in range(min_x, max_x + 1):
            if w0 >= edge0 and w1 >= edge1 and w2 >= edge2:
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
                        r = tex_bytes[tex_offset]
                        g = tex_bytes[tex_offset + 1]
                        b = tex_bytes[tex_offset + 2]
                        if shade is not None:
                            r = shade[r]
                            g = shade[g]
                            b = shade[b]
                        out_offset = idx * 4
                        if translucent:
                            _over(buf, out_offset, r, g, b, alpha)
                        else:
                            zbuf[idx] = z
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
    quad_items: Sequence[TexturedQuad],
    *,
    camera: OrthoCamera,
    target: Vec3,
    width: int,
    height: int,
    px_per_unit: float,
    alpha_cutoff: float,
    translucent_items: Sequence[TexturedQuad] = (),
    background: tuple[int, int, int, int] = PANEL_BG,
) -> Image.Image:
    """Depth-write opaque/cutout quads, then composite translucent quads back to front."""
    total_pixels = width * height
    buf = bytearray(bytes(background) * total_pixels)
    zbuf = [-math.inf] * total_pixels

    tx, ty, tz = target
    rx, ry, rz = camera.right
    ux, uy, uz = camera.up
    fx, fy, fz = camera.forward
    half_w = width * 0.5
    half_h = height * 0.5
    alpha_cutoff_byte = max(1, math.ceil(alpha_cutoff * 255.0))

    def draw(item: TexturedQuad, *, translucent: bool) -> None:
        quad, (tex_bytes, tex_w, tex_h) = item
        nx, ny, nz = quad.normal
        if nx * fx + ny * fy + nz * fz <= 1e-6:
            return

        shade = _face_shade(quad.normal, quad.shade)
        projected: list[tuple[float, float, float, float, float]] = []
        for (vx, vy, vz), (u, v) in zip(quad.vertices, quad.uvs, strict=True):
            dx = vx - tx
            dy = vy - ty
            dz = vz - tz
            sx = half_w + (dx * rx + dy * ry + dz * rz) * px_per_unit
            sy = half_h - (dx * ux + dy * uy + dz * uz) * px_per_unit
            sz = dx * fx + dy * fy + dz * fz
            projected.append((sx, sy, sz, u, v))

        for middle in (1, 2):
            _rasterize_triangle(
                buf, zbuf, width, height,
                projected[0], projected[middle], projected[middle + 1],
                tex_bytes, tex_w, tex_h, 1 if translucent else alpha_cutoff_byte, shade, translucent,
            )

    def depth(item: TexturedQuad) -> float:
        return sum(x*fx + y*fy + z*fz for x, y, z in item[0].vertices) / 4

    for item in quad_items:
        draw(item, translucent=False)
    for item in sorted(translucent_items, key=depth):
        draw(item, translucent=True)

    return Image.frombytes("RGBA", (width, height), bytes(buf))
