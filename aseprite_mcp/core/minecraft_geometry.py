"""Minecraft face geometry and Java Edition texture coordinates."""

from dataclasses import dataclass
import math
from typing import Literal

Vec3 = tuple[float, float, float]
Vec2 = tuple[float, float]
FaceDirection = Literal["north", "south", "east", "west", "up", "down"]


@dataclass(frozen=True, slots=True)
class Quad:
    """Single-sided textured quad in Minecraft block coordinates (0..16 per axis)."""

    vertices: tuple[Vec3, Vec3, Vec3, Vec3]
    uvs: tuple[Vec2, Vec2, Vec2, Vec2]
    normal: Vec3
    shade: bool = False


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
) -> tuple[Quad, ...]:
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

    quads: list[Quad] = []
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
        quads.append(Quad(vertices=corners, uvs=uvs, normal=normal, shade=shade))
    return tuple(quads)
