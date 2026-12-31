"""Pixel diagnostics and isolated-color edits on a bounded RGBA sample."""

from collections import Counter, deque
from collections.abc import Iterator
from heapq import heappush, heapreplace
from typing import Literal

from pydantic import Field

from .colors import relative_luminance
from .contracts import ContractModel, FrameIndex, LayerPath, Region

type RGBA = tuple[int, int, int, int]
type Coordinate = tuple[int, int]
type QualityCheck = Literal["alpha", "isolated", "outline", "seams", "symmetry", "components", "luminance"]

DEFAULT_QUALITY_CHECKS: tuple[QualityCheck, ...] = ("alpha", "isolated", "outline")
REVIEW_QUALITY_CHECKS: tuple[QualityCheck, ...] = ("alpha", "isolated", "components")
LARGE_REGION_CHECKS: tuple[QualityCheck, ...] = ("alpha", "components")

CARDINAL_DIRECTIONS = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}
_DIAGONALS = ((-1, -1), (1, -1), (-1, 1), (1, 1))


def quality_pixel_limit(checks: tuple[QualityCheck, ...]) -> int:
    return 262_144 if all(check in LARGE_REGION_CHECKS for check in checks) else 65_536


class PixelGrid:
    def __init__(self, region: Region, rgba: bytes):
        self.region = region
        self.rgba = rgba

    def positions(self):
        for y in range(self.region.height):
            for x in range(self.region.width):
                yield x, y

    def contains(self, x: int, y: int) -> bool:
        return 0 <= x < self.region.width and 0 <= y < self.region.height

    def at(self, x: int, y: int) -> RGBA:
        if not self.contains(x, y):
            return (0, 0, 0, 0)
        i = (y * self.region.width + x) * 4
        return self.rgba[i], self.rgba[i + 1], self.rgba[i + 2], self.rgba[i + 3]

    def source(self, x: int, y: int) -> Coordinate:
        return self.region.x + x, self.region.y + y


class AlphaCounts(ContractModel):
    transparent: int
    semi_transparent: int
    opaque: int
    samples: list[Coordinate]


class IsolatedPixels(ContractModel):
    count: int
    ratio: float
    samples: list[Coordinate]
    pixel_filter: Literal["opaque_only"] = "opaque_only"
    neighborhood: Literal["8-connected"] = "8-connected"
    match_rule: Literal["same_rgba"] = "same_rgba"
    denominator: Literal["opaque_pixels"] = "opaque_pixels"
    transparent_handling: Literal["excluded"] = "excluded"


class ComponentInfo(ContractModel):
    area: int
    bounds: Region
    sample: Coordinate


class ComponentsReport(ContractModel):
    connectivity: Literal[4, 8]
    pixel_filter: Literal["alpha_gt_0"] = "alpha_gt_0"
    count: int
    largest_area: int
    single_pixel_count: int
    single_pixel_samples: list[Coordinate]
    components: list[ComponentInfo]
    truncated: bool


class OutlineValues(ContractModel):
    count: int
    mean_value: float | None


class OutlineColor(ContractModel):
    color: str
    count: int
    sample: Coordinate


class OutlineReport(OutlineValues):
    unique_colors: int
    top_colors: list[OutlineColor]
    up: OutlineValues
    down: OutlineValues
    left: OutlineValues
    right: OutlineValues


class SeamValues(ContractModel):
    count: int
    mean_delta: float | None
    max_delta: float | None
    interior_mean_delta: float | None = None
    relative_ratio: float | None = None
    samples: list[tuple[Coordinate, Coordinate]]


class SeamReport(ContractModel):
    left_right: SeamValues
    top_bottom: SeamValues


class LuminanceSample(ContractModel):
    color: str
    luminance: float
    count: int
    sample: Coordinate


class LuminanceReport(ContractModel):
    metric: Literal["srgb_relative_luminance"] = "srgb_relative_luminance"
    visible_pixels: int
    unique_colors: int
    min_luminance: float | None
    max_luminance: float | None
    mean_luminance: float | None
    luminance_span: float | None
    darkest: LuminanceSample | None
    lightest: LuminanceSample | None
    ordered_colors: list[LuminanceSample]


class SymmetryAxis(ContractModel):
    orientation: Literal["vertical", "horizontal"]
    coordinate: float = Field(multiple_of=0.5)


class SymmetryReport(ContractModel):
    axis: SymmetryAxis
    compared: int
    deviations: int
    samples: list[tuple[Coordinate, Coordinate]]


def _not_requested(metric: object) -> bool:
    return metric is None


class PixelQualityReport(ContractModel):
    filename: str
    frame: FrameIndex
    region: Region
    source: Literal["composite", "cel", "raster"]
    layer_name: LayerPath | None = Field(default=None, exclude_if=_not_requested)
    alpha: AlphaCounts | None = Field(default=None, exclude_if=_not_requested)
    isolated: IsolatedPixels | None = Field(default=None, exclude_if=_not_requested)
    outline: OutlineReport | None = Field(default=None, exclude_if=_not_requested)
    seams: SeamReport | None = Field(default=None, exclude_if=_not_requested)
    symmetry: SymmetryReport | None = Field(default=None, exclude_if=_not_requested)
    components: ComponentsReport | None = Field(default=None, exclude_if=_not_requested)
    luminance: LuminanceReport | None = Field(default=None, exclude_if=_not_requested)


def alpha_counts(grid: PixelGrid, limit: int) -> AlphaCounts:
    transparent = opaque = semi = 0
    samples = []
    for x, y in grid.positions():
        alpha = grid.at(x, y)[3]
        if alpha == 0:
            transparent += 1
        elif alpha == 255:
            opaque += 1
        else:
            semi += 1
            if len(samples) < limit:
                samples.append(grid.source(x, y))
    return AlphaCounts(transparent=transparent, semi_transparent=semi, opaque=opaque, samples=samples)


def _orthogonal_colors(grid: PixelGrid, x: int, y: int) -> list[RGBA]:
    return [grid.at(x + dx, y + dy) for dx, dy in CARDINAL_DIRECTIONS.values()]


def _has_diagonal_color(grid: PixelGrid, x: int, y: int, color: RGBA) -> bool:
    return any(grid.at(x + dx, y + dy) == color for dx, dy in _DIAGONALS)


def isolated_pixels(grid: PixelGrid, limit: int) -> IsolatedPixels:
    opaque = count = 0
    samples = []
    for x, y in grid.positions():
        color = grid.at(x, y)
        if color[3] != 255:
            continue
        opaque += 1
        if color in _orthogonal_colors(grid, x, y) or _has_diagonal_color(grid, x, y, color):
            continue
        count += 1
        if len(samples) < limit:
            samples.append(grid.source(x, y))
    return IsolatedPixels(count=count, ratio=count / opaque if opaque else 0, samples=samples)


def _exterior(grid: PixelGrid) -> set[Coordinate]:
    exterior = set()
    pending = deque()
    width, height = grid.region.width, grid.region.height
    for x, y in grid.positions():
        if (x in (0, width - 1) or y in (0, height - 1)) and grid.at(x, y)[3] == 0:
            exterior.add((x, y))
            pending.append((x, y))
    while pending:
        x, y = pending.popleft()
        for dx, dy in CARDINAL_DIRECTIONS.values():
            neighbor = x + dx, y + dy
            if neighbor not in exterior and grid.contains(*neighbor) and grid.at(*neighbor)[3] == 0:
                exterior.add(neighbor)
                pending.append(neighbor)
    return exterior


def outline_pixels(grid: PixelGrid) -> Iterator[tuple[Coordinate, tuple[str, ...]]]:
    """Yield each local boundary position once with all sides exposed to the exterior."""
    exterior = _exterior(grid)
    for x, y in grid.positions():
        if grid.at(x, y)[3] == 0:
            continue
        exposed = []
        for name, (dx, dy) in CARDINAL_DIRECTIONS.items():
            neighbor = x + dx, y + dy
            if neighbor in exterior or not grid.contains(*neighbor):
                exposed.append(name)
        if exposed:
            yield (x, y), tuple(exposed)


def outline_values(grid: PixelGrid, limit: int) -> OutlineReport:
    values = []
    directional = {name: [] for name in CARDINAL_DIRECTIONS}
    counts = Counter()
    first_seen = {}
    for point, exposed in outline_pixels(grid):
        rgb = grid.at(*point)[:3]
        value = max(rgb) / 255
        values.append(value)
        for name in exposed:
            directional[name].append(value)

        counts[rgb] += 1
        if limit and counts[rgb] == 1:
            first_seen[rgb] = grid.source(*point)

    top_colors = [
        OutlineColor(color=f"#{r:02X}{g:02X}{b:02X}", count=count, sample=first_seen[r, g, b])
        for (r, g, b), count in counts.most_common(limit)
    ]

    def summarize(samples: list[float]) -> OutlineValues:
        return OutlineValues(count=len(samples), mean_value=sum(samples) / len(samples) if samples else None)

    return OutlineReport(
        **summarize(values).model_dump(),
        unique_colors=len(counts),
        top_colors=top_colors,
        **{name: summarize(samples) for name, samples in directional.items()},
    )


def edge_delta(first: RGBA, second: RGBA) -> float:
    alpha_first, alpha_second = first[3], second[3]
    alpha_difference = abs(alpha_first - alpha_second) * 255
    color_difference = max(abs(a * alpha_first - b * alpha_second) for a, b in zip(first[:3], second[:3], strict=True))
    return max(alpha_difference, color_difference) / (255 * 255)


def relative_seam_ratio(mean_delta: float | None, interior_mean_delta: float | None) -> float | None:
    if mean_delta is None or interior_mean_delta is None:
        return None
    if mean_delta == 0.0:
        return 0.0
    if interior_mean_delta <= 0.0:
        return None
    return mean_delta / interior_mean_delta


def seam_values(grid: PixelGrid, limit: int) -> SeamReport:
    def compare(pairs, interior_pairs) -> SeamValues:
        deltas: list[float] = []
        ranked: list[tuple[float, int, tuple[Coordinate, Coordinate]]] = []
        for idx, (first, second) in enumerate(pairs):
            difference = edge_delta(grid.at(*first), grid.at(*second))
            deltas.append(difference)
            if difference:
                ranked.append((difference, idx, (grid.source(*first), grid.source(*second))))

        interior_sum = 0.0
        interior_count = 0
        for first, second in interior_pairs:
            interior_sum += edge_delta(grid.at(*first), grid.at(*second))
            interior_count += 1

        mean_delta = sum(deltas) / len(deltas) if deltas else None
        interior_mean = interior_sum / interior_count if interior_count else None
        ranked.sort(key=lambda item: (-item[0], item[1]))
        samples = [coords for _, _, coords in ranked[:limit]]
        return SeamValues(
            count=len(deltas),
            mean_delta=mean_delta,
            max_delta=max(deltas, default=None),
            interior_mean_delta=interior_mean,
            relative_ratio=relative_seam_ratio(mean_delta, interior_mean),
            samples=samples,
        )

    width, height = grid.region.width, grid.region.height
    left_right = (((0, y), (width - 1, y)) for y in range(height) if width > 1)
    interior_h = (((x, y), (x + 1, y)) for y in range(height) for x in range(width - 1))
    top_bottom = (((x, 0), (x, height - 1)) for x in range(width) if height > 1)
    interior_v = (((x, y), (x, y + 1)) for y in range(height - 1) for x in range(width))
    return SeamReport(left_right=compare(left_right, interior_h), top_bottom=compare(top_bottom, interior_v))


def luminance_values(grid: PixelGrid, limit: int) -> LuminanceReport:
    """Measure sRGB relative luminance across all visible (alpha > 0) pixels."""
    counts: Counter[tuple[int, int, int]] = Counter()
    first_seen: dict[tuple[int, int, int], Coordinate] = {}
    visible = 0
    lum_sum = 0.0
    for x, y in grid.positions():
        r, g, b, a = grid.at(x, y)
        if a == 0:
            continue
        rgb = (r, g, b)
        visible += 1
        lum_sum += relative_luminance(r, g, b)
        counts[rgb] += 1
        if counts[rgb] == 1:
            first_seen[rgb] = grid.source(x, y)

    if not visible:
        return LuminanceReport(
            visible_pixels=0,
            unique_colors=0,
            min_luminance=None,
            max_luminance=None,
            mean_luminance=None,
            luminance_span=None,
            darkest=None,
            lightest=None,
            ordered_colors=[],
        )

    ordered = sorted(
        (
            LuminanceSample(
                color=f"#{r:02X}{g:02X}{b:02X}",
                luminance=relative_luminance(r, g, b),
                count=count,
                sample=first_seen[(r, g, b)],
            )
            for (r, g, b), count in counts.items()
        ),
        key=lambda item: (item.luminance, item.color),
    )
    darkest = ordered[0]
    lightest = ordered[-1]
    return LuminanceReport(
        visible_pixels=visible,
        unique_colors=len(ordered),
        min_luminance=darkest.luminance,
        max_luminance=lightest.luminance,
        mean_luminance=lum_sum / visible,
        luminance_span=lightest.luminance - darkest.luminance,
        darkest=darkest,
        lightest=lightest,
        ordered_colors=ordered[:limit],
    )


def symmetry_values(grid: PixelGrid, axis: SymmetryAxis, limit: int) -> SymmetryReport:
    vertical = axis.orientation == "vertical"
    width, height = grid.region.width, grid.region.height
    along, across = (width, height) if vertical else (height, width)
    origin = grid.region.x if vertical else grid.region.y
    compared = deviations = 0
    samples = []
    for line in range(across):
        visible = []
        for offset in range(along):
            point = (offset, line) if vertical else (line, offset)
            if grid.at(*point)[3] > 0:
                visible.append((offset, point))
        if not visible:
            continue
        compared += 1
        first, last = visible[0], visible[-1]
        if first[0] + last[0] + 2 * origin != 2 * axis.coordinate:
            deviations += 1
            if len(samples) < limit:
                samples.append((grid.source(*first[1]), grid.source(*last[1])))
    return SymmetryReport(axis=axis, compared=compared, deviations=deviations, samples=samples)


def connected_components(grid: PixelGrid, connectivity: Literal[4, 8], limit: int) -> ComponentsReport:
    """Group non-transparent pixels (alpha > 0) into 4- or 8-connected components."""
    offsets = tuple(CARDINAL_DIRECTIONS.values())
    if connectivity == 8:
        offsets += _DIAGONALS

    width, height = grid.region.width, grid.region.height
    remaining = bytearray(grid.rgba[3::4])
    ranked: list[tuple[tuple[int, int, int, int], ComponentInfo]] = []
    count = largest_area = 0
    single_pixel_samples: list[Coordinate] = []
    single_pixel_count = 0

    for start, alpha in enumerate(remaining):
        if not alpha:
            continue
        pending = deque([start])
        remaining[start] = 0
        area = 0
        start_y, start_x = divmod(start, width)
        min_x = max_x = start_x
        min_y = max_y = start_y
        while pending:
            y, x = divmod(pending.popleft(), width)
            area += 1
            if x < min_x:
                min_x = x
            if x > max_x:
                max_x = x
            if y < min_y:
                min_y = y
            if y > max_y:
                max_y = y
            for dx, dy in offsets:
                nx, ny = x + dx, y + dy
                if not (0 <= nx < width and 0 <= ny < height):
                    continue
                neighbor = ny * width + nx
                if remaining[neighbor]:
                    remaining[neighbor] = 0
                    pending.append(neighbor)

        count += 1
        largest_area = max(largest_area, area)
        if area == 1:
            single_pixel_count += 1
            if len(single_pixel_samples) < limit:
                single_pixel_samples.append(grid.source(start_x, start_y))

        # The heap root is the worst retained island. Break identical bounds by scan order.
        rank = (area, -min_y, -min_x, -start)
        if not limit or (len(ranked) == limit and rank <= ranked[0][0]):
            continue
        info = ComponentInfo(
            area=area,
            bounds=Region(x=grid.region.x + min_x, y=grid.region.y + min_y, width=max_x - min_x + 1, height=max_y - min_y + 1),
            sample=grid.source(start_x, start_y),
        )
        if len(ranked) < limit:
            heappush(ranked, (rank, info))
        else:
            heapreplace(ranked, (rank, info))

    return ComponentsReport(
        connectivity=connectivity,
        count=count,
        largest_area=largest_area,
        single_pixel_count=single_pixel_count,
        single_pixel_samples=single_pixel_samples,
        components=[info for _, info in sorted(ranked, reverse=True)],
        truncated=count > limit,
    )


def isolated_replacements(grid: PixelGrid, region: Region, *, protect_diagonals: bool) -> list[tuple[int, int, RGBA]]:
    replacements = []
    for source_y in range(region.y, region.y + region.height):
        for source_x in range(region.x, region.x + region.width):
            x, y = source_x - grid.region.x, source_y - grid.region.y
            color = grid.at(x, y)
            if color[3] != 255:
                continue
            neighbors = [neighbor for neighbor in _orthogonal_colors(grid, x, y) if neighbor[3] == 255]
            if len(neighbors) < 3 or color in neighbors:
                continue
            if protect_diagonals and _has_diagonal_color(grid, x, y, color):
                continue
            common = Counter(neighbors).most_common(2)
            if len(common) == 1 or common[0][1] > common[1][1]:
                replacements.append((source_x, source_y, common[0][0]))
    return replacements
