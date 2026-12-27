"""Fit a model once, compare projected pixels across backgrounds, and render optional 2D UV overlays."""

from collections.abc import Sequence
from dataclasses import dataclass
import math
from typing import Literal

from PIL import Image, ImageDraw

from ..preview_render import _draw_bitmap_text, _measure_bitmap_text
from ..sheets import PAD, ParsedBackground, SheetText, checker_image, grid_pages, sheet_pages
from .custom_block import FaceUvMapping, ModelPlan
from .geometry import FaceDirection
from .model_textures import ModelSource
from .render import FACE_CAMERAS, OrthoCamera, render_quad_scene, texture_bytes

_FACE_COLORS: dict[FaceDirection, tuple[int, int, int, int]] = {
    "north": (255, 92, 92, 230),
    "south": (82, 214, 128, 230),
    "east": (96, 176, 255, 230),
    "west": (255, 196, 72, 230),
    "up": (216, 128, 255, 230),
    "down": (96, 236, 236, 230),
}
_FACE_SHORT: dict[FaceDirection, str] = {
    "north": "N", "south": "S", "east": "E", "west": "W", "up": "U", "down": "D",
}


@dataclass(frozen=True, slots=True)
class ModelPage:
    image: Image.Image
    views: list[str]
    cell_size: int
    kind: Literal["views", "uv_overlay"] = "views"


def render_uv_guide_image(
    width: int,
    height: int,
    faces: Sequence[FaceUvMapping],
    *,
    scale: int = 1,
    backdrop: Image.Image | None = None,
) -> Image.Image:
    """Draw face UV wireframes and orientation cues in texture space (or over a scaled backdrop)."""
    out_w, out_h = width * scale, height * scale
    canvas = backdrop.copy() if backdrop is not None else Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
    overlay = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    multi_element = len({face.element_index for face in faces}) > 1
    placed_labels: list[tuple[int, int, int, int]] = []

    for face in faces:
        rect = face.pixel_rect
        x0 = rect.x * scale
        y0 = rect.y * scale
        x1 = (rect.x + rect.width) * scale - 1
        y1 = (rect.y + rect.height) * scale - 1
        color = _FACE_COLORS[face.direction]
        fill = (color[0], color[1], color[2], 32 if backdrop is not None else 44)
        draw.rectangle((x0, y0, x1, y1), fill=fill, outline=color)
        if scale >= 4 and x1 - x0 >= 3 and y1 - y0 >= 3:
            draw.rectangle((x0 + 1, y0 + 1, x1 - 1, y1 - 1), outline=(0, 0, 0, 140))

        # Draw crisp bitmap tags only when there is enough scaled room to read them cleanly.
        if scale >= 4:
            tag = _FACE_SHORT[face.direction]
            if multi_element:
                tag = f"{face.element_index}:{tag}"
            if face.rotation:
                tag += f"R{face.rotation}"
            if face.mirrored_x or face.mirrored_y:
                tag += "M"
            tw = _measure_bitmap_text(tag)
            box_w, box_h = x1 - x0 + 1, y1 - y0 + 1
            if box_w >= tw + 4 and box_h >= 9:
                lx, ly = x0 + 2, y0 + 2
                # Nudge vertically if overlapping faces share the exact same corner.
                for px0, py0, px1, py1 in placed_labels:
                    if not (lx + tw + 2 < px0 or lx > px1 or ly + 7 < py0 or ly > py1):
                        ly = py1 + 2
                if ly + 7 <= y1:
                    draw.rectangle((lx - 1, ly - 1, lx + tw + 1, ly + 6), fill=(18, 20, 24, 210))
                    _draw_bitmap_text(overlay, lx, ly, tag, color)
                    placed_labels.append((lx - 1, ly - 1, lx + tw + 1, ly + 6))

    return Image.alpha_composite(canvas, overlay)


def _render_uv_pages(plan: ModelPlan, source: ModelSource) -> list[ModelPage]:
    preferred = 288
    panels: list[tuple[str, Image.Image, int]] = []
    for slot_name, image in source.images.items():
        summary = source.report.uv_mappings[slot_name]
        max_dim = max(image.width, image.height)
        scale = max(1, preferred // max_dim) if max_dim <= preferred else 1
        scaled_w, scaled_h = image.width * scale, image.height * scale
        bg = checker_image(scaled_w, scaled_h, max(4, min(12, scale)))
        resized = image.resize((scaled_w, scaled_h), Image.Resampling.NEAREST)
        bg = Image.alpha_composite(bg, resized)
        rendered = render_uv_guide_image(image.width, image.height, summary.faces, scale=scale, backdrop=bg)
        flags = []
        if summary.has_overlapping_uv:
            flags.append("shared")
        if summary.has_mirrored_uv:
            flags.append("mirrored")
        suffix = f" ({', '.join(flags)})" if flags else ""
        label = f"{slot_name} {image.width}x{image.height} {scale}x{suffix}"
        panels.append((label, rendered, max(scaled_w, scaled_h)))

    text = SheetText.load(None, 1)
    max_w = max(max(panel.width, text.width(label)) for label, panel, _ in panels)
    max_h = max(panel.height for _, panel, _ in panels)
    line = text.height
    title = f"Java {plan.version.version}   UV Overlay   {plan.preset or (plan.model_path.name if plan.model_path else 'custom')}"
    pages: list[ModelPage] = []
    for sheet, group, cols in sheet_pages(
        title, text, len(panels),
        left=PAD, top=2 * PAD + line,
        col_pitch=max_w + PAD, row_pitch=max_h + line + PAD,
        columns=min(3, len(panels)), rows=len(panels),
    ):
        chunk = panels[group.start:group.stop]
        view_names: list[str] = []
        cell_size = 0
        for index, (label, panel, size) in enumerate(chunk):
            x = PAD + (index % cols) * (max_w + PAD)
            y = 2 * PAD + line + (index // cols) * (max_h + line + PAD)
            text.draw(sheet, x, y, max_w, line, label)
            sheet.paste(panel, (x + (max_w - panel.width) // 2, y + line + (max_h - panel.height) // 2))
            view_names.append(f"uv:{label.split()[0]}")
            cell_size = max(cell_size, size)
        pages.append(ModelPage(sheet, view_names, cell_size, kind="uv_overlay"))
    return pages


def render_model_pages(
    plan: ModelPlan, source: ModelSource, views: list[FaceDirection], backgrounds: list[ParsedBackground],
    *, uv_overlay: bool = False,
) -> list[ModelPage]:
    cameras = {"SE / above": (45, 35.264), "NW / below": (-135, -35.264)}
    cameras.update({view: FACE_CAMERAS[view] for view in views})
    textures = {name: texture_bytes(image) for name, image in source.images.items()}
    opaque, translucent = [], []
    offsets = []
    for element in plan.elements:
        for face in element.faces:
            batch = translucent if source.report.slots[face.slot].render_layer == "translucent" else opaque
            batch.append((face.quad, textures[face.slot]))
            offsets.extend((x - 8, y - 8, z - 8) for x, y, z in face.quad.vertices)

    names = list(cameras)
    renders = {}

    def panel(row: int, column: int, edge: int) -> Image.Image:
        if column not in renders:
            camera = OrthoCamera.from_angles(*cameras[names[column]])
            # Preserve the block center and leave room for protruding elements.
            span = max(abs(math.sumprod(pt, axis)) for pt in offsets for axis in (camera.right, camera.up))
            renders[column] = render_quad_scene(
                opaque, translucent_items=translucent, camera=camera, target=(8, 8, 8),
                width=edge, height=edge, px_per_unit=(edge - 16) / (2 * max(8, span)),
                alpha_cutoff=0.1, background=(0, 0, 0, 0),
            )
        canvas = backgrounds[row].image(edge, edge)
        canvas.alpha_composite(renders[column])
        return canvas

    shape_name = plan.model_path.name if plan.model_path is not None else (plan.preset or "custom")
    title = f"Java {plan.version.version}   {shape_name}   {plan.uv_mode}   {source.report.render_layer}"
    pages = [
        ModelPage(sheet, names[group.start:group.stop], edge, kind="views")
        for sheet, group, edge in grid_pages(
            title, names, [bg.label for bg in backgrounds], SheetText.load(None, 1), panel, preferred=288,
        )
    ]
    if uv_overlay:
        pages.extend(_render_uv_pages(plan, source))
    return pages
