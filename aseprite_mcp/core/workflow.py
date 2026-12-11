"""Centralized workflow stage mapping and machine-readable `next` guidance."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..tool_catalog import TOOL_CATALOG
from .contracts import NextStep
from .image_read import is_raster_image
from .pixel_metrics import PixelQualityReport
from .pixel_sample import MAX_LAYER_REVIEW_PIXELS


def _next_step(target: str, *, when: str, args: dict[str, Any]) -> NextStep:
    spec = TOOL_CATALOG[target]
    if spec.tier == "extension":
        return NextStep(tool="call_tool", step=spec.stage.step, when=when, args={"name": target, "arguments": args})
    return NextStep(tool=target, step=spec.stage.step, when=when, args=args)


def _search_step(*, when: str, args: dict[str, Any]) -> NextStep:
    return NextStep(tool="search_tools", step=0, when=when, args=args)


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
            _next_step(
                "review_frame",
                when="inline review failed after write; retry review separately",
                args=_with_filename({"frame_index": frame}, target_filename),
            )
        ]
    snapshot_id = _attr(review_payload, "snapshot_id")
    review_arg: dict[str, Any] = {"frame_index": frame}
    if snapshot_id:
        review_arg["before_id"] = snapshot_id
    return [
        _next_step(
            "draw_sprite_maps",
            when="iterate on layers and compare against the latest snapshot",
            args=_with_filename({
                "maps": [{"layer_name": layer_hint, "frame_index": frame, "rows": ["."]}],
                "review": review_arg,
            }, target_filename),
        ),
        _next_step(
            "export_frame",
            when="export the reviewed frame once pixels are finalized",
            args=_with_filename({"frame_index": frame, "output_filename": "output.png", "scale": 1}, target_filename),
        ),
    ]


def _pixel_quality_next(report: PixelQualityReport) -> list[NextStep]:
    target = {"filename": report.filename, "frame_index": report.frame, "region": report.region.model_dump(),
              "preview_scale": "auto", "grid_mode": "none"}
    if report.layer_name is not None:
        target.update(layer_name=report.layer_name, preview_mode="layer")
    steps = []
    if report.alpha is not None and report.alpha.semi_transparent:
        steps.append(_next_step("review_frame", when="check intended alpha on contrasting backgrounds",
                                args={**target, "backgrounds": ["dark", "light"]}))
    if report.isolated is not None and report.isolated.count:
        steps.append(_next_step("review_frame", when="locate isolated pixels before deciding which to keep",
                                args={**target, "show_grid": True}))
        if report.source == "composite":
            steps.append(_next_step("get_sprite_info", when="identify the original cel before patching",
                                    args={"filename": report.filename}))
    if report.seams is not None and (report.seams.left_right.max_delta or report.seams.top_bottom.max_delta):
        steps.append(_next_step("review_frame", when="check the appearance of these tile edges in repetition",
                                args={**target, "tile_preview": True}))
    if report.symmetry is not None and report.symmetry.deviations:
        steps.append(_next_step("review_frame", when="check the silhouette near the reported extent deviations",
                                args={**target, "diagnostic_views": ["silhouette"]}))
    return steps or [_next_step("review_frame", when="review the sampled artwork in context", args=target)]


def build_next_steps(
    tool_name: str | None,
    *,
    arguments: Mapping[str, Any] | None = None,
    data: Any = None,
) -> list[NextStep]:
    """Return machine-readable follow-up actions for a completed tool call."""
    role = TOOL_CATALOG[tool_name].role if tool_name not in (None, "search_tools") else "default"
    if role == "terminal":
        return []

    if tool_name == "inspect_pixel_quality":
        return _pixel_quality_next(data)

    target_filename = _resolve_target_filename(arguments, data)

    if tool_name == "create_canvas":
        first_layer = _first_layer(data)
        return [
            _next_step(
                "draw_sprite_maps",
                when="draw pixels onto the initialized layers",
                args=_with_filename({
                    "palette": {"A": "#000000"},
                    "maps": [{"layer_name": first_layer, "frame_index": 1, "rows": ["A"]}],
                }, target_filename),
            ),
            _next_step(
                "add_frames",
                when="add another animation frame if animating",
                args=_with_filename({"count": 1}, target_filename),
            ),
        ]

    if tool_name == "create_layered_sprite":
        first_layer = _first_layer(data)
        return [
            _next_step(
                "review_frame",
                when="visually inspect the created layered sprite",
                args=_with_filename({"frame_index": 1, "preview_scale": "auto", "grid_mode": "none"}, target_filename),
            ),
            _next_step(
                "draw_sprite_maps",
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
            _next_step(
                "review_frame",
                when="inspect the copied project",
                args={"filename": copied, "frame_index": 1},
            ),
            _next_step(
                "draw_sprite_maps",
                when="edit the copied project without altering the original",
                args={"filename": copied, "maps": [{"layer_name": "Layer 1", "frame_index": 1, "rows": ["."]}]},
            ),
        ]

    if tool_name == "review_frame":
        filename, frame, region = data.filename, data.frame, data.region
        first_preview = data.previews[0]
        selections = data.cels if data.cel is None else [data.cel]
        has_source = first_preview.layer_name is None or any(
            cel.layer_name == first_preview.layer_name and cel.status != "missing_cel" for cel in selections
        )
        inspections = []
        if has_source and region.width * region.height <= MAX_LAYER_REVIEW_PIXELS:
            quality_args = {"filename": filename, "frame_index": frame, "region": region.model_dump()}
            if first_preview.layer_name is not None:
                quality_args["layer_name"] = first_preview.layer_name
            inspections.append(_next_step("inspect_pixel_quality", when="measure alpha, isolated colors, or outline values",
                                          args=quality_args))
        if filename and is_raster_image(filename):
            return [
                _next_step(
                    "create_canvas",
                    when="create an editable native project matching this reference image",
                    args={"width": region.width, "height": region.height, "filename": "sprite.aseprite"},
                ),
                _next_step(
                    "review_contact_sheet",
                    when="compare this reference side-by-side with native projects",
                    args={"filenames": [filename]},
                ),
                *inspections,
            ]
        snapshot_id = data.snapshot_id
        layer_hint = data.cel.layer_name if data.cel is not None else "Layer 1"
        steps: list[NextStep] = [
            _next_step(
                "draw_sprite_maps",
                when="apply pixel refinements to layers",
                args=_with_filename({
                    "maps": [{"layer_name": layer_hint, "frame_index": frame, "rows": ["."]}],
                    **({"review": {"frame_index": frame, "before_id": snapshot_id}} if snapshot_id else {}),
                }, filename),
            )
        ]
        if snapshot_id:
            steps.append(
                _next_step(
                    "review_frame",
                    when="verify pixel changes against this baseline after editing",
                    args=_with_filename({"frame_index": frame, "before_id": snapshot_id, "grid_mode": "none"}, filename),
                )
            )
        steps.append(
            _next_step(
                "export_frame",
                when="export the reviewed frame as a PNG",
                args=_with_filename({"frame_index": frame, "output_filename": "output.png", "scale": 1}, filename),
            )
        )
        steps.extend(inspections)
        return steps

    if tool_name == "review_contact_sheet":
        return [
            _next_step(
                "draw_sprite_maps",
                when="adjust a sprite after comparing proportions or colors",
                args={"filename": "target.aseprite", "maps": [{"layer_name": "Layer 1", "frame_index": 1, "rows": ["."]}]},
            ),
            _next_step(
                "export_sprite",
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
                _next_step(
                    "review_frame",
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
            _next_step(
                "review_frame",
                when="inspect the composite preview and capture snapshot_id",
                args=_with_filename({"frame_index": frame, "preview_scale": "auto", "grid_mode": "none"}, target_filename),
            ),
            _next_step(
                "export_frame",
                when="export frame once reviewed",
                args=_with_filename({"frame_index": frame, "output_filename": "output.png", "scale": 1}, target_filename),
            ),
        ]

    if role == "inspect":
        filename = (arguments or {}).get("filename", "") if arguments else ""
        if isinstance(filename, str) and filename and is_raster_image(filename):
            return [
                _next_step(
                    "create_canvas",
                    when="start a new native project from this reference image",
                    args={"width": 16, "height": 16, "filename": "sprite.aseprite"},
                ),
                _next_step(
                    "review_contact_sheet",
                    when="compare reference side-by-side",
                    args={"filenames": [filename]},
                ),
            ]
        frame = _frame_from_args(arguments, data)
        return [
            _next_step(
                "draw_sprite_maps",
                when="edit target layers or frames",
                args=_with_filename({"maps": [{"layer_name": "Layer 1", "frame_index": frame, "rows": ["."]}]}, target_filename),
            ),
            _next_step(
                "review_frame",
                when="visually preview the frame",
                args=_with_filename({"frame_index": frame}, target_filename),
            ),
        ]

    if tool_name == "search_tools":
        tools = _attr(data, "tools") or []
        if not tools:
            return [
                _search_step(
                    when="browse available tool categories with an empty query",
                    args={"query": "", "limit": 10},
                )
            ]
        top = tools[0]
        top_name = _attr(top, "name", "")
        examples = _attr(top, "examples")
        sample_args = examples[0] if isinstance(examples, list) and examples else {}
        if _attr(top, "inputSchema") is None:
            return [
                _search_step(
                    when=f"fetch complete inputSchema and examples for {top_name}",
                    args={"query": top_name, "detail": "full", "limit": 1},
                )
            ]
        return [
            _next_step(
                top_name, when=f"execute {top_name} using the matching example", args=sample_args,
            )
        ]

    if tool_name in ("generate_color_ramp", "list_palette_presets"):
        return [
            _next_step(
                "create_canvas",
                when="create a new project with this palette",
                args={"width": 16, "height": 16, "filename": "sprite.aseprite"},
            ),
            _next_step(
                "draw_sprite_maps",
                when="paint using these colors and sync the project palette",
                args={"sync_palette": True, "palette": {"A": "#000000"}, "maps": [{"layer_name": "Layer 1", "frame_index": 1, "rows": ["A"]}]},
            ),
        ]

    if tool_name in ("list_text_fonts", "measure_text"):
        return [
            _next_step(
                "draw_text",
                when="render measured text onto a sprite layer",
                args={"text": "A", "font": "<font>", "x": 0, "y": 0, "layer_name": "label", "frame_index": 1},
            )
        ]

    if tool_name == "list_convolution_matrices":
        return [
            _next_step(
                "apply_convolution",
                when="apply a convolution matrix to an existing cel",
                args={"matrix": "sharpen-3x3", "layer_name": "Layer 1", "frame_index": 1},
            )
        ]

    if tool_name == "start_preview_server":
        port = _attr(data, "port", 8000) or 8000
        return [
            _next_step(
                "stop_preview_server",
                when="stop the preview server when done",
                args={"port": port},
            )
        ]

    if tool_name in ("add_layer", "add_group", "add_frame", "add_frames"):
        layer_hint = _first_layer(data)
        return [
            _next_step(
                "draw_sprite_maps",
                when="draw into the added layer or frame",
                args=_with_filename({"palette": {"A": "#000000"}, "maps": [{"layer_name": layer_hint, "frame_index": 1, "rows": ["A"]}]}, target_filename),
            ),
            _next_step(
                "review_frame",
                when="inspect the updated sprite",
                args=_with_filename({"frame_index": 1}, target_filename),
            ),
        ]

    frame = _frame_from_args(arguments, data)
    return [
        _next_step(
            "review_frame",
            when="inspect the edited frame",
            args=_with_filename({"frame_index": frame, "preview_scale": "auto", "grid_mode": "none"}, target_filename),
        ),
        _next_step(
            "export_frame",
            when="export the finalized frame",
            args=_with_filename({"frame_index": frame, "output_filename": "output.png", "scale": 1}, target_filename),
        ),
    ]
