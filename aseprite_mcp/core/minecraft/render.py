"""Orthographic nearest-neighbor rasterization of Minecraft model quads."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math

from PIL import Image

from ..sheets import BACKGROUND_PRESETS
from .geometry import Quad, Vec3

PANEL_BG = BACKGROUND_PRESETS["dark"]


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


def translate_quad(quad: Quad, dx: float, dy: float, dz: float) -> Quad:
    v0, v1, v2, v3 = quad.vertices
    return Quad(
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
    quad_items: Sequence[tuple[Quad, tuple[bytes, int, int]]],
    *,
    camera: OrthoCamera,
    target: Vec3,
    width: int,
    height: int,
    px_per_unit: float,
    alpha_cutoff: float,
    background: tuple[int, int, int, int] = PANEL_BG,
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
