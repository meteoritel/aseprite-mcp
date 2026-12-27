"""Fit a model once, compare projected pixels across backgrounds, and render optional 2D UV overlays."""

from collections.abc import Sequence
from dataclasses import dataclass
import math
from typing import Annotated, Literal

from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image, ImageDraw
from pydantic import Field

from ..contracts import ContractModel, NonEmptyStr
from ..preview_render import _draw_bitmap_text, _measure_bitmap_text
from ..sheets import (
    AUTO_PREVIEW_MAX_EDGE, AUTO_PREVIEW_MAX_PIXELS, PAD, ParsedBackground, SheetText, checker_image,
    grid_pages_with_placements, sheet_pages,
)
from .custom_block import FaceUvMapping, ModelPlan
from .geometry import FaceDirection, HorizontalFacing
from .model_textures import ModelSource
from .render import (
    CORNER_CAMERAS, DEFAULT_MODEL_CORNERS, FACE_CAMERAS, ModelView, OrthoCamera,
    render_quad_scene, resolve_front_relative_camera, texture_bytes,
)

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


class CameraAngleSpec(ContractModel):
    azimuth: Annotated[float, Field(ge=-180, le=180)] = Field(
        description="Horizontal camera azimuth in degrees (0=south, 90=east, +-180=north, -90=west).",
    )
    elevation: Annotated[float, Field(ge=-90, le=90)] = Field(
        description="Vertical camera elevation in degrees (0=level, 90=top-down, -90=bottom-up).",
    )
    label: NonEmptyStr | None = Field(
        default=None, description="Optional panel title; defaults to formatted azimuth/elevation.",
    )


class ModelPreviewPanel(ContractModel):
    view: str
    label: str
    background: str | None = None
    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class ModelPage:
    image: Image.Image
    views: list[str]
    cell_size: int
    panels: list[ModelPreviewPanel]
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
    tint = Image.new("RGBA", (out_w, out_h))
    fill = ImageDraw.Draw(tint)
    lines = Image.new("RGBA", (out_w, out_h))
    draw = ImageDraw.Draw(lines)

    multi_element = len({face.element_index for face in faces}) > 1
    labels: list[tuple[tuple[int, int, int, int], str, FaceDirection]] = []

    for face in faces:
        rect = face.pixel_rect
        x0 = rect.x * scale
        y0 = rect.y * scale
        x1 = (rect.x + rect.width) * scale - 1
        y1 = (rect.y + rect.height) * scale - 1
        color = _FACE_COLORS[face.direction]
        # Nested UV crops share the backdrop. Fill the regions beneath all borders and labels.
        fill.rectangle((x0, y0, x1, y1), fill=(*color[:3], 32 if backdrop is not None else 44))
        draw.rectangle((x0, y0, x1, y1), outline=color)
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
                for (px0, py0, px1, py1), _, _ in labels:
                    if lx + tw + 1 >= px0 and lx - 1 <= px1 and ly + 6 >= py0 and ly - 1 <= py1:
                        ly = py1 + 3
                if ly + 7 <= y1:
                    labels.append(((lx - 1, ly - 1, lx + tw + 1, ly + 6), tag, face.direction))

    for bounds, tag, direction in labels:
        draw.rectangle(bounds, fill=(18, 20, 24, 210))
        _draw_bitmap_text(lines, bounds[0] + 1, bounds[1] + 1, tag, _FACE_COLORS[direction])
    canvas.alpha_composite(tint)
    canvas.alpha_composite(lines)
    return canvas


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
        rendered = render_uv_guide_image(image.width, image.height, summary.faces or (), scale=scale, backdrop=bg)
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
        panel_boxes: list[ModelPreviewPanel] = []
        cell_size = 0
        for index, (label, panel, size) in enumerate(chunk):
            x = PAD + (index % cols) * (max_w + PAD)
            y = 2 * PAD + line + (index // cols) * (max_h + line + PAD)
            text.draw(sheet, x, y, max_w, line, label)
            paste_x = x + (max_w - panel.width) // 2
            paste_y = y + line + (max_h - panel.height) // 2
            sheet.paste(panel, (paste_x, paste_y))
            view_id = f"uv:{label.split()[0]}"
            view_names.append(view_id)
            panel_boxes.append(ModelPreviewPanel(
                view=view_id, label=label, background=None,
                x=paste_x, y=paste_y, width=panel.width, height=panel.height,
            ))
            cell_size = max(cell_size, size)
        pages.append(ModelPage(sheet, view_names, cell_size, panel_boxes, kind="uv_overlay"))
    return pages


def _format_angle(value: float) -> str:
    rounded = round(value, 1)
    return str(int(rounded)) if rounded == int(rounded) else f"{rounded:g}"


def _resolve_model_cameras(
    views: Sequence[ModelView],
    include_default_corners: bool,
    *,
    front_facing: HorizontalFacing = "north",
    custom_views: Sequence[CameraAngleSpec] = (),
) -> list[tuple[str, str, tuple[float, float]]]:
    ordered: list[ModelView] = list(DEFAULT_MODEL_CORNERS) if include_default_corners else []
    for view in views:
        if view not in ordered:
            ordered.append(view)
    if not ordered and not custom_views:
        raise ToolError("include_default_corners=false requires at least one entry in views or custom_views")
    resolved: list[tuple[str, str, tuple[float, float]]] = []
    for view in ordered:
        if view in CORNER_CAMERAS:
            label, angles = CORNER_CAMERAS[view]
            resolved.append((view, label, angles))
        elif view in ("front", "front_left_3q", "front_right_3q"):
            label, angles = resolve_front_relative_camera(view, front_facing)
            resolved.append((view, label, angles))
        else:
            resolved.append((view, view, FACE_CAMERAS[view]))
    for index, custom in enumerate(custom_views, start=1):
        default_label = f"az{_format_angle(custom.azimuth)} el{_format_angle(custom.elevation)}"
        resolved.append((f"custom:{index}", custom.label or default_label, (custom.azimuth, custom.elevation)))
    return resolved


def render_model_pages(
    plan: ModelPlan,
    source: ModelSource,
    views: Sequence[ModelView],
    backgrounds: list[ParsedBackground],
    *,
    custom_views: Sequence[CameraAngleSpec] = (),
    include_default_corners: bool = True,
    bare: bool = False,
    panel_size: int | None = None,
    uv_overlay: bool = False,
) -> list[ModelPage]:
    cameras = _resolve_model_cameras(
        views, include_default_corners, front_facing=plan.front_facing, custom_views=custom_views,
    )
    textures = {name: texture_bytes(image) for name, image in source.images.items()}
    opaque, translucent = [], []
    vertices = []
    for element in plan.elements:
        for face in element.faces:
            detected = source.report.slots[face.slot].detected_render_layer
            batch = translucent if detected == "translucent" or plan.forces_translucency(face) else opaque
            batch.append((face.quad, textures[face.slot]))
            vertices.extend(face.quad.vertices)

    xs = [pt[0] for pt in vertices]
    ys = [pt[1] for pt in vertices]
    zs = [pt[2] for pt in vertices]
    inside_unit_block = (
        min(xs) >= 0.0 and max(xs) <= 16.0
        and min(ys) >= 0.0 and max(ys) <= 16.0
        and min(zs) >= 0.0 and max(zs) <= 16.0
    )
    if inside_unit_block:
        # Preserve the unit block center for standard single-block geometry.
        target = (8.0, 8.0, 8.0)
    else:
        # Center oversized / multiblock geometry (-16..32) symmetrically on its AABB midpoint.
        target = ((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0, (min(zs) + max(zs)) / 2.0)
    offsets = [(x - target[0], y - target[1], z - target[2]) for x, y, z in vertices]

    labels = [label for _, label, _ in cameras]
    renders: dict[tuple[int, int], Image.Image] = {}

    def panel(row: int, column: int, edge: int) -> Image.Image:
        key = (column, edge)
        if key not in renders:
            _, _, angles = cameras[column]
            camera = OrthoCamera.from_angles(*angles)
            span = max(abs(math.sumprod(pt, axis)) for pt in offsets for axis in (camera.right, camera.up))
            renders[key] = render_quad_scene(
                opaque, translucent_items=translucent, camera=camera, target=target,
                width=edge, height=edge, px_per_unit=(edge - 16) / (2 * max(8.0, span)),
                alpha_cutoff=0.1, background=(0, 0, 0, 0),
            )
        canvas = backgrounds[row].image(edge, edge)
        canvas.alpha_composite(renders[key])
        return canvas

    preferred = panel_size or 288
    pages: list[ModelPage] = []
    if bare:
        row_count = len(backgrounds)
        edge = min(
            preferred,
            AUTO_PREVIEW_MAX_EDGE // row_count,
            math.isqrt(AUTO_PREVIEW_MAX_PIXELS // row_count),
        )
        max_cols = min(
            len(cameras),
            AUTO_PREVIEW_MAX_EDGE // edge,
            AUTO_PREVIEW_MAX_PIXELS // (edge * edge * row_count),
        )
        for start in range(0, len(cameras), max_cols):
            group = range(start, min(len(cameras), start + max_cols))
            sheet = Image.new("RGBA", (len(group) * edge, row_count * edge), (0, 0, 0, 0))
            panel_boxes: list[ModelPreviewPanel] = []
            for position, column in enumerate(group):
                view_id, label, _ = cameras[column]
                for row, bg in enumerate(backgrounds):
                    tile_x, tile_y = position * edge, row * edge
                    sheet.paste(panel(row, column, edge), (tile_x, tile_y))
                    panel_boxes.append(ModelPreviewPanel(
                        view=view_id, label=label, background=bg.label,
                        x=tile_x, y=tile_y, width=edge, height=edge,
                    ))
            pages.append(ModelPage(sheet, labels[group.start:group.stop], edge, panel_boxes, kind="views"))
    else:
        shape_name = plan.model_path.name if plan.model_path is not None else (plan.preset or "custom")
        title = f"Java {plan.version.version}   {shape_name}   {plan.uv_mode}   {source.report.render_layer}"
        for sheet, group, edge, placements in grid_pages_with_placements(
            title, labels, [bg.label for bg in backgrounds], SheetText.load(None, 1), panel, preferred=preferred,
        ):
            panel_boxes = [
                ModelPreviewPanel(
                    view=cameras[item.column][0],
                    label=cameras[item.column][1],
                    background=backgrounds[item.row].label,
                    x=item.x,
                    y=item.y,
                    width=item.width,
                    height=item.height,
                )
                for item in placements
            ]
            pages.append(ModelPage(sheet, labels[group.start:group.stop], edge, panel_boxes, kind="views"))

    if uv_overlay:
        pages.extend(_render_uv_pages(plan, source))
    return pages
