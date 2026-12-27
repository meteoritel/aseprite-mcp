"""Compare neighboring texels along shared world edges and within a tiled face."""

from collections import defaultdict
from dataclasses import dataclass
from typing import Literal

from ..contracts import ContractModel
from .block import BlockSource, DIRECTIONS
from .geometry import FaceDirection, Quad, Vec3, build_element_quads
from ..pixel_metrics import (
    Coordinate, PixelGrid, SeamReport, SeamValues, edge_delta, relative_seam_ratio, seam_values,
)

Edge = Literal["left", "right", "top", "bottom"]
# Quad corners follow UV top-left, bottom-left, bottom-right, top-right.
CORNERS: dict[Edge, tuple[int, int]] = {"left": (0, 1), "right": (3, 2), "top": (0, 3), "bottom": (1, 2)}


def cube_faces(shaded: bool) -> dict[FaceDirection, Quad]:
    quads = build_element_quads(
        (0, 0, 0), (16, 16, 16), dict.fromkeys(DIRECTIONS, (0, 0, 16, 16)), shade=shaded,
    )
    return dict(zip(DIRECTIONS, quads, strict=True))


class EdgeComparison(ContractModel):
    first_slot: str
    first_edge: Edge
    second_slot: str
    second_edge: Edge
    reversed: bool
    edges: list[str]
    difference: SeamValues
    local_samples: list[tuple[Coordinate, Coordinate]]


@dataclass(frozen=True, slots=True)
class WorldEdge:
    face: FaceDirection
    edge: Edge
    start: Vec3


def edge_pixel(edge: Edge, i: int, size: int) -> Coordinate:
    if edge == "left":
        return 0, i
    if edge == "right":
        return size - 1, i
    if edge == "top":
        return i, 0
    return i, size - 1


def _adjacent_faces():
    shared: dict[frozenset[Vec3], list[WorldEdge]] = defaultdict(list)
    for face, quad in cube_faces(False).items():
        for edge, (a, b) in CORNERS.items():
            start, end = quad.vertices[a], quad.vertices[b]
            shared[frozenset((start, end))].append(WorldEdge(face, edge, start))
    for first, second in shared.values():
        yield first, second


def compare_seams(block: BlockSource) -> tuple[dict[str, SeamReport], list[EdgeComparison]]:
    size = block.size
    grids = {name: PixelGrid(region, block.images[name].tobytes()) for name, region in block.slots.items()}
    tiled = {name: seam_values(grid, 8) for name, grid in grids.items()}
    comparisons = {}
    for a, b in _adjacent_faces():
        left, right = block.rule.faces[a.face], block.rule.faces[b.face]
        reverse = a.start != b.start
        label = f"{a.face}.{a.edge} - {b.face}.{b.edge}"
        key = (frozenset(((left, a.edge), (right, b.edge))), reverse)
        if key in comparisons:
            comparisons[key].edges.append(label)
            continue
        first, second = grids[left], grids[right]
        ranked: list[tuple[float, int, tuple[Coordinate, Coordinate], tuple[Coordinate, Coordinate]]] = []
        differences = []
        for i in range(size):
            p = edge_pixel(a.edge, i, size)
            q = edge_pixel(b.edge, size - i - 1 if reverse else i, size)
            delta = edge_delta(first.at(*p), second.at(*q))
            differences.append(delta)
            if delta:
                ranked.append((delta, i, (p, q), (first.source(*p), second.source(*q))))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        local = [item[2] for item in ranked[:8]]
        samples = [item[3] for item in ranked[:8]]
        mean_delta = sum(differences) / size
        first_base = tiled[left].left_right.interior_mean_delta if a.edge in ("left", "right") else tiled[left].top_bottom.interior_mean_delta
        second_base = tiled[right].left_right.interior_mean_delta if b.edge in ("left", "right") else tiled[right].top_bottom.interior_mean_delta
        baselines = [val for val in (first_base, second_base) if val is not None]
        interior_mean = sum(baselines) / len(baselines) if baselines else None
        comparisons[key] = EdgeComparison(
            first_slot=left, first_edge=a.edge, second_slot=right, second_edge=b.edge, reversed=reverse,
            edges=[label], local_samples=local, difference=SeamValues(
                count=size,
                mean_delta=mean_delta,
                max_delta=max(differences),
                interior_mean_delta=interior_mean,
                relative_ratio=relative_seam_ratio(mean_delta, interior_mean),
                samples=samples,
            ),
        )
    return tiled, list(comparisons.values())
