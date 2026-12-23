"""Pure Python + Pillow orthographic 3D software renderer and review sheet layout for Minecraft plants."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from PIL import Image, ImageDraw, UnidentifiedImageError
from mcp.server.mcpserver.exceptions import ToolError

from .minecraft_plant import (
    GroundBlock,
    LoadedPlantSource,
    PlantGround,
    PlantModel,
    PlantStage,
    PlantView,
)
from .minecraft_geometry import Quad, build_element_quads
from .minecraft_render import PANEL_BG, OrthoCamera, render_quad_scene, texture_bytes, translate_quad
from .minecraft_sheets import SheetText, grid_pages
from .preview_render import _checker_image

GROUND_DEPTH = 6.0
SINGLE_WORLD_SPAN = 32.0
CLUSTER_GRID_SIZE = 3
CLUSTER_WORLD_WIDTH = 66.0
CLUSTER_WORLD_HEIGHT = 54.0

_SOURCE_BORDER = (96, 104, 118, 255)
_VIEW_LABELS: dict[PlantView, str] = {
    "isometric": "ISO",
    "front": "FRONT",
    "side": "SIDE",
    "top": "TOP",
}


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
    views: tuple[str, ...]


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


def _ground_slab_quads(
    base_y: float,
    grid_size: int,
    textures: GroundTextures,
) -> list[tuple[Quad, tuple[bytes, int, int]]]:
    top_tex = texture_bytes(textures.top)
    side_tex = texture_bytes(textures.side)
    y0 = base_y - GROUND_DEPTH
    y1 = base_y
    extent = grid_size * 16.0
    quads: list[tuple[Quad, tuple[bytes, int, int]]] = []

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


def render_single_plant_view(
    stage_image: Image.Image,
    model: PlantModel,
    view: PlantView,
    *,
    cell_size: int,
    ground_textures: GroundTextures | None,
) -> Image.Image:
    """Render one single-block plant model from one orthographic view at uniform world scale."""
    quad_items: list[tuple[Quad, tuple[bytes, int, int]]] = []
    if ground_textures is not None:
        quad_items.extend(_ground_slab_quads(model.base_y, 1, ground_textures))

    plant_tex = texture_bytes(stage_image)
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
    quad_items: list[tuple[Quad, tuple[bytes, int, int]]] = []
    if ground_textures is not None:
        quad_items.extend(_ground_slab_quads(model.base_y, CLUSTER_GRID_SIZE, ground_textures))

    plant_tex = texture_bytes(stage_image)
    for gz in range(CLUSTER_GRID_SIZE):
        dz = gz * 16.0
        for gx in range(CLUSTER_GRID_SIZE):
            dx = gx * 16.0
            for quad in model.quads:
                quad_items.append((translate_quad(quad, dx, 0.0, dz), plant_tex))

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
    panel = Image.new("RGBA", (width, height), PANEL_BG)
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
    text: SheetText | None = None,
    labels: Sequence[str] = (),
    explicit_ages: bool = False,
) -> list[RenderedPreviewPage]:
    typography = text or SheetText.load(None, 1)
    ground_by_model: dict[str, GroundTextures | None] = {}
    for model in models:
        kind = resolve_ground_kind(ground, model)
        ground_by_model[model.name] = load_ground_textures(kind, resource_root) if kind is not None else None

    def caption(stage: PlantStage) -> str:
        name = f"Stage {stage.stage_index}"
        if labels and not typography.missing:
            name = f"{labels[stage.stage_index]}  S{stage.stage_index}"
        title = f"{name}  Frame {stage.frame_index}"
        if explicit_ages and stage.age_range is not None:
            lo, hi = stage.age_range
            span = str(lo) if lo == hi else f"{lo}-{hi}"
            title += f"  {source.growth_property} {span}"
        return title

    def plant(stage: PlantStage, model: PlantModel, view: PlantView, edge: int) -> Image.Image:
        return render_single_plant_view(
            stage.image, model, view, cell_size=edge, ground_textures=ground_by_model[model.name],
        )

    title = f"Minecraft {minecraft_version}   Template Preview   {source.canvas_size}x{source.canvas_size}"
    single = len(source.stages) == 1
    if single:
        stage = source.stages[0]
        title += "   " + caption(stage)
        columns = ["Source", *(_VIEW_LABELS[v] for v in views)]
        rows = [m.name.title() for m in models]

        def panel(row: int, col: int, edge: int) -> Image.Image:
            if col == 0:
                return _render_source_panel(stage.image, edge, edge)
            return plant(stage, models[row], views[col - 1], edge)

    else:
        pairs = [(model, view) for model in models for view in views]
        rows = ["Source", *(f"{model.name.title()} {_VIEW_LABELS[view]}" for model, view in pairs)]
        columns = [caption(item) for item in source.stages]

        def panel(row: int, col: int, edge: int) -> Image.Image:
            current = source.stages[col]
            if row == 0:
                return _render_source_panel(current.image, edge, edge)
            model, view = pairs[row - 1]
            return plant(current, model, view, edge)

    pages = []
    for sheet, group, size in grid_pages(title, columns, rows, typography, panel):
        stages = source.stages if single else source.stages[group.start:group.stop]
        visible_views = tuple(views[i - 1] for i in group if i) if single else tuple(views)
        pages.append(RenderedPreviewPage(
            "overview", sheet, len(pages) + 1, tuple(s.stage_index for s in stages),
            tuple(s.frame_index for s in stages), size, visible_views,
        ))

    if cluster:
        selected = cluster_stage or source.stages[-1]
        heading = f"3x3 Cluster   Minecraft {minecraft_version}   {caption(selected)}"

        def cluster_panel(row: int, col: int, edge: int) -> Image.Image:
            model = models[col]
            return render_cluster_panel(
                selected.image, model, width=edge, height=edge, ground_textures=ground_by_model[model.name],
            )

        for sheet, _, size in grid_pages(
            heading, [m.name.title() for m in models], ["Cluster"], typography, cluster_panel, preferred=396,
        ):
            pages.append(RenderedPreviewPage(
                "cluster", sheet, None, (selected.stage_index,), (selected.frame_index,), size, ("isometric",),
            ))
    return pages
