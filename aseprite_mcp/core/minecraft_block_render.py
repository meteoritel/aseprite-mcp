"""Orthographic block views, repeat walls and aligned edge comparison panels."""

from collections.abc import Sequence
from dataclasses import dataclass
import math
from typing import Literal

from PIL import Image

from .minecraft_block import BlockSource
from .minecraft_geometry import FaceDirection
from .minecraft_render import OrthoCamera, PANEL_BG, render_quad_scene, texture_bytes, translate_quad
from .minecraft_seams import Edge, EdgeComparison, cube_faces, edge_pixel
from .minecraft_sheets import PAD, SheetText, fits_page
from .pixel_metrics import edge_delta
from .preview_render import _CHROME_BG, _checker_image

WallMode = Literal["tile", "array", "mixed"]
BlockBackground = Literal["dark", "light", "checker"]
PageKind = Literal["overview", "views", "wall-tile", "wall-array", "wall-mixed", "seams"]
_CAMERAS = {"south": (0, 0), "north": (180, 0), "east": (90, 0), "west": (-90, 0),
            "up": (0, 90), "down": (0, -90)}


@dataclass(frozen=True, slots=True)
class BlockPage:
    kind: PageKind
    image: Image.Image
    slots: list[str]
    views: list[str]
    scale: float


@dataclass(frozen=True, slots=True)
class Panel:
    title: str
    image: Image.Image
    slots: tuple[str, ...]
    view: str


def _background(w: int, h: int, kind: BlockBackground) -> Image.Image:
    if kind == "checker":
        return _checker_image(w, h, 12)
    return Image.new("RGBA", (w, h), PANEL_BG if kind == "dark" else (230, 232, 235, 255))


def _fit(size: int, limit: int) -> int:
    return limit if size > limit else (limit // size) * size


def _net(block: BlockSource, edge: int, bg: BlockBackground) -> Image.Image:
    net = _background(edge * block.rule.columns, edge * block.rule.rows, bg)
    for name, (x, y) in block.rule.origins.items():
        image = block.images[name].resize((edge, edge), Image.Resampling.NEAREST)
        net.alpha_composite(image, (x * edge, y * edge))
    return net


def _project(
    block: BlockSource, camera: OrthoCamera, edge: int, shaded: bool, bg: BlockBackground,
    *, array: bool = False,
) -> tuple[Image.Image, str, float]:
    faces = cube_faces(shaded)
    textures = {name: texture_bytes(image) for name, image in block.images.items()}
    count = 3 if array else 1
    visible = []
    items = []
    for direction, quad in faces.items():
        dot = sum(a*b for a, b in zip(quad.normal, camera.forward, strict=True))
        if dot <= 1e-6:
            continue
        visible.append(direction.title())
        texture = textures[block.rule.faces[direction]]
        for x in range(count):
            for y in range(count):
                if direction == "east" and x < count-1 or direction == "west" and x > 0:
                    continue
                if direction == "up" and y < count-1 or direction == "down" and y > 0:
                    continue
                items.append((translate_quad(quad, 16*x, 16*y, 0), texture))

    width = 16 * count
    extent = (width, width, 16)
    span = max(sum(abs(a)*b for a, b in zip(axis, extent, strict=True)) for axis in (camera.right, camera.up))
    px_per_unit = (edge - 16) / span
    render = render_quad_scene(
        items, camera=camera, target=(width / 2, width / 2, 8), width=edge, height=edge,
        px_per_unit=px_per_unit, alpha_cutoff=0, background=(0, 0, 0, 0),
    )
    canvas = _background(edge, edge, bg)
    canvas.alpha_composite(render)
    return canvas, " / ".join(visible), px_per_unit * 16 / block.size


def _pack(
    kind: PageKind, title: str, panels: list[Panel], text: SheetText, columns: int, scale: float,
) -> list[BlockPage]:
    width = max(p.image.width for p in panels)
    height = max(p.image.height for p in panels)
    line = text.height
    col_pitch, row_pitch = width + PAD, height + line + PAD
    columns = min(columns, len(panels))
    rows = 1
    while fits_page(PAD + columns * col_pitch, 2 * PAD + line + (rows + 1) * row_pitch):
        rows += 1
    capacity = rows * columns
    pages = []
    for start in range(0, len(panels), capacity):
        chunk = panels[start:start+capacity]
        page_w = PAD + columns * col_pitch
        page_h = 2 * PAD + line + math.ceil(len(chunk) / columns) * row_pitch
        canvas = Image.new("RGBA", (page_w, page_h), _CHROME_BG)
        heading = title if capacity >= len(panels) else f"{title}   Page {len(pages)+1}"
        text.draw(canvas, PAD, PAD, page_w - 2*PAD, line, heading)
        slots = []
        for index, panel in enumerate(chunk):
            x = PAD + index % columns * col_pitch
            y = 2 * PAD + line + index // columns * row_pitch
            text.draw(canvas, x, y, width, line, panel.title)
            canvas.paste(panel.image, (x + (width-panel.image.width)//2, y + line + (height-panel.image.height)//2))
            slots.extend(panel.slots)
        pages.append(BlockPage(kind, canvas, list(dict.fromkeys(slots)), [p.view for p in chunk], scale))
    return pages


def _wall(
    block: BlockSource, slot: str, size: int, bg: BlockBackground, *, mixed: bool = False,
) -> Image.Image:
    detail = 3 * size
    thumbnail = 3 * block.size
    include_thumb = thumbnail < detail
    width = max(detail, 304)
    panel = _background(width, detail + (thumbnail + PAD if include_thumb else 0), bg)
    for y in range(3):
        for x in range(3):
            name = "front" if mixed and x == y == 1 else slot
            source = block.images[name]
            scaled = source.resize((size, size), Image.Resampling.NEAREST)
            panel.alpha_composite(scaled, ((width-detail)//2 + x*size, y*size))
            if include_thumb:
                panel.alpha_composite(source, ((width-thumbnail)//2 + x*block.size, detail+PAD + y*block.size))
    return panel


def _seam_panels(block: BlockSource, seams: Sequence[EdgeComparison]) -> list[Panel]:
    def band(a: str, first: Edge, b: str, second: Edge, reverse: bool) -> Panel:
        n = block.size
        left, right = block.images[a], block.images[b]
        pixels = Image.new("RGBA", (n, 3))
        for i in range(n):
            one = left.getpixel(edge_pixel(first, i, n))
            two = right.getpixel(edge_pixel(second, n-1-i if reverse else i, n))
            value = round(255 * edge_delta(one, two))
            pixels.putpixel((i, 0), one)
            pixels.putpixel((i, 1), (value, round(value * 0.48), 32, 255))
            pixels.putpixel((i, 2), two)
        width = _fit(n, 512)
        image = _background(512, 60, "checker")
        image.alpha_composite(pixels.resize((width, 60), Image.Resampling.NEAREST), ((512-width)//2, 0))
        order = f"{n-1}..0" if reverse else f"0..{n-1}"
        title = f"{a} {first} [0..{n-1}]  /  {b} {second} [{order}]"
        return Panel(title, image, (a, b), title)

    panels = []
    for name in block.images:
        panels.append(band(name, "left", name, "right", False))
        panels.append(band(name, "top", name, "bottom", False))
    for seam in seams:
        panels.append(band(seam.first_slot, seam.first_edge, seam.second_slot, seam.second_edge, seam.reversed))
    return panels


def render_block_pages(
    block: BlockSource, version: str, text: SheetText, views: Sequence[FaceDirection],
    walls: Sequence[WallMode], shaded: bool, bg: BlockBackground, seams: Sequence[EdgeComparison] | None,
) -> list[BlockPage]:
    name = block.template
    slots = tuple(block.images)
    heading = f"Minecraft {version}   {name}   {block.size}x{block.size}   Template Preview"
    main = -135 if "front" in slots else 45
    upper = OrthoCamera.from_angles(main, 30)
    lower = OrthoCamera.from_angles(main + 180, -30)
    net_edge = _fit(block.size, 336 // max(block.rule.columns, block.rule.rows))
    net = _net(block, net_edge, bg)
    ratio = net_edge / block.size
    panels = [Panel(f"Texture Net  {ratio:g}x", net, slots, "net")]
    for camera in (upper, lower):
        image, label, _ = _project(block, camera, 336, shaded, bg)
        panels.append(Panel(label, image, slots, label))
    pages = _pack("overview", heading, panels, text, 3, ratio)

    if views:
        panels = []
        for view in views:
            image, label, face_scale = _project(block, OrthoCamera.from_angles(*_CAMERAS[view]), 300, shaded, bg)
            slot = block.rule.faces[view]
            panels.append(Panel(f"{label}  /  {slot}", image, (slot,), view))
        pages.extend(_pack("views", heading, panels, text, 3, face_scale))

    size = _fit(block.size, 104)
    for mode in walls:
        if mode == "tile":
            panels = []
            for slot in slots:
                panel = _wall(block, slot, size, bg)
                panels.append(Panel(f"{slot}  3x3  {size/block.size:g}x", panel, (slot,), slot))
            pages.extend(_pack("wall-tile", f"{name}   Tiled textures", panels, text, 3, size / block.size))
        elif mode == "array":
            image, label, array_scale = _project(block, upper, 640, shaded, bg, array=True)
            panel = Panel(label, image, slots, "array")
            pages.extend(_pack("wall-array", f"{name}   3x3x1   Default orientation", [panel], text, 1, array_scale))
        else:
            image = _wall(block, "side", size, bg, mixed=True)
            panel = Panel("Side / Front / Side", image, ("front", "side"), "mixed")
            pages.extend(_pack("wall-mixed", "Simulated Layout", [panel], text, 1, size / block.size))
    if seams is not None:
        bands = _seam_panels(block, seams)
        pages.extend(_pack("seams", f"{name}   Edge A / Difference / Edge B", bands, text, 2, _fit(block.size, 512) / block.size))
    return pages
