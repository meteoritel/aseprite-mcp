"""Centralized workflow stage mapping and machine-readable `next` guidance."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .contracts import NextStep
from .image_read import is_raster_image

STEP_INIT = 1
STEP_EDIT = 2
STEP_REVIEW = 3
STEP_EXPORT = 4
STEP_UTILITY = 0

TOOL_STEPS: dict[str, int] = {
    "create_canvas": STEP_INIT,
    "create_layered_sprite": STEP_INIT,
    "review_frame": STEP_REVIEW,
    "review_contact_sheet": STEP_REVIEW,
    "get_sprite_info": STEP_REVIEW,
    "get_sprite_map": STEP_REVIEW,
    "get_pixel_color": STEP_REVIEW,
    "get_pixels_rect": STEP_REVIEW,
    "get_composite_pixel": STEP_REVIEW,
    "get_composite_rect": STEP_REVIEW,
    "compare_frames": STEP_REVIEW,
    "get_color_stats": STEP_REVIEW,
    "get_palette": STEP_REVIEW,
    "extract_palette": STEP_REVIEW,
    "render_onion_skin": STEP_REVIEW,
    "validate_scene": STEP_REVIEW,
    "audit_animation": STEP_REVIEW,
    "list_slices": STEP_REVIEW,
    "get_tile_at": STEP_REVIEW,
    "get_tilemap_info": STEP_REVIEW,
    "export_sprite": STEP_EXPORT,
    "export_frame": STEP_EXPORT,
    "export_tag": STEP_EXPORT,
    "export_spritesheet": STEP_EXPORT,
    "export_layers": STEP_EXPORT,
    "export_minecraft_texture": STEP_EXPORT,
    "export_slices_to_minecraft": STEP_EXPORT,
    "copy_sprite": STEP_EXPORT,
    "search_tools": STEP_UTILITY,
    "call_tool": STEP_UTILITY,
    "list_palette_presets": STEP_UTILITY,
    "generate_color_ramp": STEP_UTILITY,
    "list_convolution_matrices": STEP_UTILITY,
    "list_text_fonts": STEP_UTILITY,
    "measure_text": STEP_UTILITY,
    "start_preview_server": STEP_UTILITY,
    "stop_preview_server": STEP_UTILITY,
}

_TERMINAL_EXPORTS = frozenset({
    "export_sprite",
    "export_frame",
    "export_tag",
    "export_spritesheet",
    "export_layers",
    "export_minecraft_texture",
    "export_slices_to_minecraft",
    "render_onion_skin",
    "stop_preview_server",
})

_INSPECT_TOOLS = frozenset({
    "get_sprite_info",
    "get_sprite_map",
    "get_pixel_color",
    "get_pixels_rect",
    "get_composite_pixel",
    "get_composite_rect",
    "compare_frames",
    "get_color_stats",
    "get_palette",
    "extract_palette",
    "validate_scene",
    "audit_animation",
    "list_slices",
    "get_tile_at",
    "get_tilemap_info",
})


def _attr(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _first_layer(data: Any) -> str | list[str]:
    paths = _attr(data, "layer_paths") or []
    if paths:
        tuple_paths = [tuple(path) for path in paths if isinstance(path, list) and path]
        for path in paths:
            if not isinstance(path, list) or not path:
                continue
            prefix = tuple(path)
            is_group_prefix = any(len(other) > len(prefix) and other[:len(prefix)] == prefix for other in tuple_paths)
            if not is_group_prefix:
                return path[0] if len(path) == 1 else path
        first = paths[0]
        if isinstance(first, list) and len(first) == 1:
            return first[0]
        return first
    return "Layer 1"


def _frame_from_args(arguments: Mapping[str, Any] | None, data: Any) -> int:
    if isinstance(_attr(data, "frame"), int):
        return _attr(data, "frame")
    if arguments:
        if isinstance(arguments.get("frame_index"), int):
            return arguments["frame_index"]
        maps = arguments.get("maps")
        if isinstance(maps, list) and maps:
            frame = _attr(maps[0], "frame_index")
            if isinstance(frame, int):
                return frame
    return 1


def _resolve_target_filename(arguments: Mapping[str, Any] | None, data: Any) -> str | None:
    filename = _attr(data, "filename")
    if isinstance(filename, str) and filename:
        return filename
    if arguments:
        arg_filename = arguments.get("filename")
        if isinstance(arg_filename, str) and arg_filename:
            return arg_filename
    return None


def _with_filename(args: dict[str, Any], filename: str | None) -> dict[str, Any]:
    if filename:
        return {"filename": filename, **args}
    return args


def _inline_review_next(
    data: Any, frame: int, layer_hint: str | list[str], target_filename: str | None = None,
) -> list[NextStep]:
    review_payload = _attr(data, "review")
    if review_payload is None:
        return []
    if _attr(review_payload, "error") is not None:
        return [
            NextStep(
                tool="review_frame",
                step=STEP_REVIEW,
                when="inline review failed after write; retry review separately",
                args=_with_filename({"frame_index": frame}, target_filename),
            )
        ]
    snapshot_id = _attr(review_payload, "snapshot_id")
    review_arg: dict[str, Any] = {"frame_index": frame}
    if snapshot_id:
        review_arg["before_id"] = snapshot_id
    return [
        NextStep(
            tool="draw_sprite_maps",
            step=STEP_EDIT,
            when="iterate on layers and compare against the latest snapshot",
            args=_with_filename({
                "maps": [{"layer_name": layer_hint, "frame_index": frame, "rows": ["."]}],
                "review": review_arg,
            }, target_filename),
        ),
        NextStep(
            tool="export_frame",
            step=STEP_EXPORT,
            when="export the reviewed frame once pixels are finalized",
            args=_with_filename({"frame_index": frame, "output_filename": "output.png", "scale": 1}, target_filename),
        ),
    ]


def build_next_steps(
    tool_name: str,
    *,
    arguments: Mapping[str, Any] | None = None,
    data: Any = None,
) -> list[NextStep]:
    """Return machine-readable follow-up actions for a completed tool call."""
    if tool_name in _TERMINAL_EXPORTS:
        return []

    target_filename = _resolve_target_filename(arguments, data)

    if tool_name == "create_canvas":
        first_layer = _first_layer(data)
        return [
            NextStep(
                tool="draw_sprite_maps",
                step=STEP_EDIT,
                when="draw pixels onto the initialized layers",
                args=_with_filename({
                    "palette": {"A": "#000000"},
                    "maps": [{"layer_name": first_layer, "frame_index": 1, "rows": ["A"]}],
                }, target_filename),
            ),
            NextStep(
                tool="add_frame",
                step=STEP_EDIT,
                when="add another animation frame if animating",
                args=_with_filename({}, target_filename),
            ),
        ]

    if tool_name == "create_layered_sprite":
        first_layer = _first_layer(data)
        return [
            NextStep(
                tool="review_frame",
                step=STEP_REVIEW,
                when="visually inspect the created layered sprite",
                args=_with_filename({"frame_index": 1, "preview_scale": "auto", "grid_mode": "none"}, target_filename),
            ),
            NextStep(
                tool="draw_sprite_maps",
                step=STEP_EDIT,
                when="refine individual layers",
                args=_with_filename({
                    "palette": {"A": "#000000"},
                    "maps": [{"layer_name": first_layer, "frame_index": 1, "rows": ["A"]}],
                }, target_filename),
            ),
        ]

    if tool_name == "copy_sprite":
        copied = (_attr(data, "files") or [""])[0]
        return [
            NextStep(
                tool="review_frame",
                step=STEP_REVIEW,
                when="inspect the copied project",
                args={"filename": copied, "frame_index": 1},
            ),
            NextStep(
                tool="draw_sprite_maps",
                step=STEP_EDIT,
                when="edit the copied project without altering the original",
                args={"filename": copied, "maps": [{"layer_name": "Layer 1", "frame_index": 1, "rows": ["."]}]},
            ),
        ]

    if tool_name == "review_frame":
        filename = _attr(data, "filename", "") or ""
        frame = _attr(data, "frame", 1) or 1
        if filename and is_raster_image(filename):
            region = _attr(data, "region")
            width = _attr(region, "width", 16) or 16
            height = _attr(region, "height", 16) or 16
            return [
                NextStep(
                    tool="create_canvas",
                    step=STEP_INIT,
                    when="create an editable native project matching this reference image",
                    args={"width": width, "height": height, "filename": "sprite.aseprite"},
                ),
                NextStep(
                    tool="review_contact_sheet",
                    step=STEP_REVIEW,
                    when="compare this reference side-by-side with native projects",
                    args={"filenames": [filename]},
                ),
            ]
        snapshot_id = _attr(data, "snapshot_id")
        cel = _attr(data, "cel")
        layer_hint = _attr(cel, "layer_name") if cel is not None else "Layer 1"
        steps: list[NextStep] = [
            NextStep(
                tool="draw_sprite_maps",
                step=STEP_EDIT,
                when="apply pixel refinements to layers",
                args=_with_filename({
                    "maps": [{"layer_name": layer_hint, "frame_index": frame, "rows": ["."]}],
                    **({"review": {"frame_index": frame, "before_id": snapshot_id}} if snapshot_id else {}),
                }, filename),
            )
        ]
        if snapshot_id:
            steps.append(
                NextStep(
                    tool="review_frame",
                    step=STEP_REVIEW,
                    when="verify pixel changes against this baseline after editing",
                    args=_with_filename({"frame_index": frame, "before_id": snapshot_id, "grid_mode": "none"}, filename),
                )
            )
        steps.append(
            NextStep(
                tool="export_frame",
                step=STEP_EXPORT,
                when="export the reviewed frame as a PNG",
                args=_with_filename({"frame_index": frame, "output_filename": "output.png", "scale": 1}, filename),
            )
        )
        return steps

    if tool_name == "review_contact_sheet":
        return [
            NextStep(
                tool="draw_sprite_maps",
                step=STEP_EDIT,
                when="adjust a sprite after comparing proportions or colors",
                args={"filename": "target.aseprite", "maps": [{"layer_name": "Layer 1", "frame_index": 1, "rows": ["."]}]},
            ),
            NextStep(
                tool="export_sprite",
                step=STEP_EXPORT,
                when="export finalized sprites",
                args={"output_filename": "output.png"},
            ),
        ]

    if tool_name == "run_lua_script":
        frame = 1
        if arguments and isinstance(arguments.get("review"), Mapping):
            frame = arguments["review"].get("frame_index") or 1
        inline = _inline_review_next(data, frame, "Layer 1", target_filename)
        if inline:
            return inline
        if target_filename:
            return [
                NextStep(
                    tool="review_frame",
                    step=STEP_REVIEW,
                    when="inspect sprite pixels if the script modified a project",
                    args=_with_filename({"frame_index": 1}, target_filename),
                )
            ]
        return []

    if tool_name == "draw_sprite_maps":
        frame = _frame_from_args(arguments, data)
        layer_hint = _first_layer(data)
        inline = _inline_review_next(data, frame, layer_hint, target_filename)
        if inline:
            return inline
        return [
            NextStep(
                tool="review_frame",
                step=STEP_REVIEW,
                when="inspect the composite preview and capture snapshot_id",
                args=_with_filename({"frame_index": frame, "preview_scale": "auto", "grid_mode": "none"}, target_filename),
            ),
            NextStep(
                tool="export_frame",
                step=STEP_EXPORT,
                when="export frame once reviewed",
                args=_with_filename({"frame_index": frame, "output_filename": "output.png", "scale": 1}, target_filename),
            ),
        ]

    if tool_name in _INSPECT_TOOLS:
        filename = (arguments or {}).get("filename", "") if arguments else ""
        if isinstance(filename, str) and filename and is_raster_image(filename):
            return [
                NextStep(
                    tool="create_canvas",
                    step=STEP_INIT,
                    when="start a new native project from this reference image",
                    args={"width": 16, "height": 16, "filename": "sprite.aseprite"},
                ),
                NextStep(
                    tool="review_contact_sheet",
                    step=STEP_REVIEW,
                    when="compare reference side-by-side",
                    args={"filenames": [filename]},
                ),
            ]
        frame = _frame_from_args(arguments, data)
        return [
            NextStep(
                tool="draw_sprite_maps",
                step=STEP_EDIT,
                when="edit target layers or frames",
                args=_with_filename({"maps": [{"layer_name": "Layer 1", "frame_index": frame, "rows": ["."]}]}, target_filename),
            ),
            NextStep(
                tool="review_frame",
                step=STEP_REVIEW,
                when="visually preview the frame",
                args=_with_filename({"frame_index": frame}, target_filename),
            ),
        ]

    if tool_name == "search_tools":
        tools = _attr(data, "tools") or []
        if not tools:
            return [
                NextStep(
                    tool="search_tools",
                    step=STEP_UTILITY,
                    when="browse available tool categories with an empty query",
                    args={"query": "", "limit": 10},
                )
            ]
        top = tools[0]
        top_name = _attr(top, "name", "")
        invocation = _attr(top, "invocation", "direct")
        examples = _attr(top, "examples")
        sample_args = examples[0] if isinstance(examples, list) and examples else {}
        if _attr(top, "inputSchema") is None:
            return [
                NextStep(
                    tool="search_tools",
                    step=STEP_UTILITY,
                    when=f"fetch complete inputSchema and examples for {top_name}",
                    args={"query": top_name, "detail": "full", "limit": 1},
                )
            ]
        if invocation == "call_tool":
            return [
                NextStep(
                    tool="call_tool",
                    step=TOOL_STEPS.get(top_name, STEP_EDIT),
                    when=f"execute extension tool {top_name}",
                    args={"name": top_name, "arguments": sample_args},
                )
            ]
        return [
            NextStep(
                tool=top_name,
                step=TOOL_STEPS.get(top_name, STEP_EDIT),
                when=f"call {top_name} directly",
                args=sample_args,
            )
        ]

    if tool_name in ("generate_color_ramp", "list_palette_presets"):
        return [
            NextStep(
                tool="create_canvas",
                step=STEP_INIT,
                when="create a new project with this palette",
                args={"width": 16, "height": 16, "filename": "sprite.aseprite"},
            ),
            NextStep(
                tool="draw_sprite_maps",
                step=STEP_EDIT,
                when="paint using these colors and sync the project palette",
                args={"sync_palette": True, "palette": {"A": "#000000"}, "maps": [{"layer_name": "Layer 1", "frame_index": 1, "rows": ["A"]}]},
            ),
        ]

    if tool_name in ("list_text_fonts", "measure_text"):
        return [
            NextStep(
                tool="call_tool",
                step=STEP_EDIT,
                when="render measured text onto a sprite layer",
                args={"name": "draw_text", "arguments": {"text": "A", "font": "<font>", "x": 0, "y": 0, "layer_name": "label", "frame_index": 1}},
            )
        ]

    if tool_name == "list_convolution_matrices":
        return [
            NextStep(
                tool="call_tool",
                step=STEP_EDIT,
                when="apply a convolution matrix to an existing cel",
                args={"name": "apply_convolution", "arguments": {"matrix": "sharpen-3x3", "layer_name": "Layer 1", "frame_index": 1}},
            )
        ]

    if tool_name == "start_preview_server":
        port = _attr(data, "port", 8000) or 8000
        return [
            NextStep(
                tool="call_tool",
                step=STEP_UTILITY,
                when="stop the preview server when done",
                args={"name": "stop_preview_server", "arguments": {"port": port}},
            )
        ]

    if tool_name in ("add_layer", "add_group", "add_frame", "add_frames"):
        layer_hint = _first_layer(data)
        return [
            NextStep(
                tool="draw_sprite_maps",
                step=STEP_EDIT,
                when="draw into the added layer or frame",
                args=_with_filename({"palette": {"A": "#000000"}, "maps": [{"layer_name": layer_hint, "frame_index": 1, "rows": ["A"]}]}, target_filename),
            ),
            NextStep(
                tool="review_frame",
                step=STEP_REVIEW,
                when="inspect the updated sprite",
                args=_with_filename({"frame_index": 1}, target_filename),
            ),
        ]

    frame = _frame_from_args(arguments, data)
    return [
        NextStep(
            tool="review_frame",
            step=STEP_REVIEW,
            when="inspect the edited frame",
            args=_with_filename({"frame_index": frame, "preview_scale": "auto", "grid_mode": "none"}, target_filename),
        ),
        NextStep(
            tool="export_frame",
            step=STEP_EXPORT,
            when="export the finalized frame",
            args=_with_filename({"frame_index": frame, "output_filename": "output.png", "scale": 1}, target_filename),
        ),
    ]
