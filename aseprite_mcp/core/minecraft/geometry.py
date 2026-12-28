"""Minecraft face geometry and Java Edition texture coordinates."""

from dataclasses import dataclass
import math
from typing import Literal

Vec3 = tuple[float, float, float]
Vec2 = tuple[float, float]
FaceDirection = Literal["north", "south", "east", "west", "up", "down"]
HorizontalFacing = Literal["north", "south", "east", "west"]
HORIZONTAL_FACINGS: tuple[HorizontalFacing, ...] = ("north", "east", "south", "west")


def facing_y_rotation(front_facing: HorizontalFacing, target_facing: HorizontalFacing) -> int:
    """Clockwise Minecraft blockstate Y rotation (0/90/180/270) turning front_facing onto target_facing."""
    base = HORIZONTAL_FACINGS.index(front_facing)
    target = HORIZONTAL_FACINGS.index(target_facing)
    return ((target - base) % 4) * 90


UV = tuple[float, float, float, float]
UVMode = Literal["auto_relative", "auto_size", "stretch"]
_AXES: dict[FaceDirection, int] = {"west": 0, "east": 0, "down": 1, "up": 1, "north": 2, "south": 2}


@dataclass(frozen=True, slots=True)
class Quad:
    """Single-sided textured quad in Minecraft block coordinates (0..16 per axis)."""

    vertices: tuple[Vec3, Vec3, Vec3, Vec3]
    uvs: tuple[Vec2, Vec2, Vec2, Vec2]
    normal: Vec3
    direction: FaceDirection
    shade: bool = False

    @property
    def oriented_plane(self) -> tuple[float, ...]:
        """Group matching planes after rotation, keeping opposing contact surfaces separate."""
        offset = math.sumprod(self.normal, self.vertices[0])
        return tuple(round(component, 8) for component in (*self.normal, offset))


def coplanar_overlap(first: Quad, second: Quad) -> bool:
    """Test positive area on a common plane using the separating axes of both parallelograms."""
    # Dropping the dominant normal component preserves the area test even for slanted faces.
    drop = max(range(3), key=lambda axis: abs(first.normal[axis]))
    i, j = (drop + 1) % 3, (drop + 2) % 3
    for quad in (first, second):
        origin = quad.vertices[0]
        for corner in (quad.vertices[1], quad.vertices[3]):
            dx, dy = corner[i] - origin[i], corner[j] - origin[j]
            a = [dx * p[j] - dy * p[i] for p in first.vertices]
            b = [dx * p[j] - dy * p[i] for p in second.vertices]
            overlap = min(max(a), max(b)) - max(min(a), min(b))
            if overlap <= 1e-8 * math.hypot(dx, dy):
                return False
    return True


@dataclass(frozen=True, slots=True)
class Rotation:
    angles: Vec3
    origin: Vec3
    rescale: bool = False

    def transform(self, point: Vec3, *, normal: bool = False) -> Vec3:
        pivot = (0, 0, 0) if normal else self.origin
        values = [v - o for v, o in zip(point, pivot, strict=True)]
        for axis, angle in enumerate(self.angles):
            if not angle:
                continue
            radians = math.radians(angle)
            c, s = math.cos(radians), math.sin(radians)
            scale = 1.0
            if self.rescale:
                if abs(c) < 1e-10:
                    raise ValueError("Disable rescale for quarter turns (cosine is zero)")
                scale = abs(c) if normal else 1 / abs(c)
            i, j = (axis + 1) % 3, (axis + 2) % 3
            a, b = values[i], values[j]
            values[i] = (a*c - b*s) * scale
            values[j] = (a*s + b*c) * scale
        if normal:
            length = math.hypot(*values)
            return values[0] / length, values[1] / length, values[2] / length
        return values[0] + pivot[0], values[1] + pivot[1], values[2] + pivot[2]


def projected_uv(start: Vec3, end: Vec3, direction: FaceDirection) -> UV:
    """Implicit Java UV rectangle, before adjusting out-of-block coordinates."""
    x, y, z = start
    X, Y, Z = end
    return {
        "south": (x, 16-Y, X, 16-y),
        "north": (16-X, 16-Y, 16-x, 16-y),
        "east": (16-Z, 16-Y, 16-z, 16-y),
        "west": (z, 16-Y, Z, 16-y),
        "up": (x, z, X, Z),
        "down": (x, 16-Z, X, 16-z),
    }[direction]


def automatic_uv(
    start: Vec3, end: Vec3, direction: FaceDirection, mode: UVMode, *, rotation: int = 0,
) -> UV:
    if mode == "stretch":
        return 0, 0, 16, 16
    u, v, right, bottom = projected_uv(start, end, direction)
    # Invert the face turn on the whole sprite so adjoining rotated pieces still line up.
    for _ in range(rotation // 90):
        u, v, right, bottom = v, 16 - right, bottom, 16 - u
    width, height = min(16, right - u), min(16, bottom - v)
    # Slide an overflowing interval back into the sprite without shrinking it.
    left = min(max(u, 0), 16 - width) if mode == "auto_relative" else 0
    top = min(max(v, 0), 16 - height) if mode == "auto_relative" else 0
    return left, top, left + width, top + height


def boundary_face(quad: Quad, rotation: Rotation | None) -> FaceDirection | None:
    if rotation and any(angle % 90 for angle in rotation.angles):
        return None
    eps = 1e-8
    if any(v < -eps or v > 16 + eps for corner in quad.vertices for v in corner):
        return None
    for name, axis in _AXES.items():
        positive = name in ("east", "up", "south")
        plane = 16 if positive else 0
        if quad.normal[axis] * (1 if positive else -1) > 1 - eps:
            if all(abs(corner[axis] - plane) <= eps for corner in quad.vertices):
                return name
    return None


def face_has_area(start: Vec3, end: Vec3, direction: FaceDirection) -> bool:
    normal_axis = _AXES[direction]
    return all(start[axis] != end[axis] for axis in range(3) if axis != normal_axis)


def build_element_quads(
    from_pt: Vec3,
    to_pt: Vec3,
    faces: dict[FaceDirection, UV],
    *,
    rotation: Rotation | None = None,
    uv_rotations: dict[FaceDirection, int] | None = None,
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
        if not face_has_area(from_pt, to_pt, direction):
            continue
        if rotation is not None:
            corners = tuple(rotation.transform(vertex) for vertex in corners)
            normal = rotation.transform(normal, normal=True)

        nu1, nv1, nu2, nv2 = u1 / 16.0, v1 / 16.0, u2 / 16.0, v2 / 16.0
        uvs: tuple[Vec2, Vec2, Vec2, Vec2] = (
            (nu1, nv1),
            (nu1, nv2),
            (nu2, nv2),
            (nu2, nv1),
        )
        if uv_rotations:
            offset = uv_rotations.get(direction, 0) // 90
            uvs = uvs[offset:] + uvs[:offset]
        quads.append(Quad(vertices=corners, uvs=uvs, normal=normal, direction=direction, shade=shade))
    return tuple(quads)
