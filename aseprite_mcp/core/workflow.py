"""Centralized workflow stage mapping and machine-readable `next` guidance."""

from __future__ import annotations

from collections.abc import Mapping
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..tool_catalog import TOOL_CATALOG, sprite_map_example
from .contracts import MAX_SHEET_ITEMS, LayerPath, NextStep
from .gif import is_gif
from .image_read import is_raster_image
from .pixel_metrics import DEFAULT_QUALITY_CHECKS, LARGE_REGION_CHECKS, PixelQualityReport, quality_pixel_limit
from .pixel_sample import MAX_LAYER_REVIEW_PIXELS
from .preview_render import PreviewBudgetError
from .sheets import parse_backgrounds
from .state import resolve_filename, resolve_path

if TYPE_CHECKING:
    from .frame_review import EditReview, FrameReview, ReviewFailure
    from ..tools.canvas import ModelCanvas
    from ..tools.review import ModelReviewResult


def _next_step(
    target: str, *, when: str, args: dict[str, Any], missing: tuple[str, ...] = (),
) -> NextStep:
    spec = TOOL_CATALOG[target]
    if spec.tier == "extension":
        return NextStep(tool="call_tool", step=spec.stage.step, when=when, missing_args=list(missing),
                        args={"name": target, "arguments": args})
    return NextStep(tool=target, step=spec.stage.step, when=when, args=args, missing_args=list(missing))


def _edit_target_next(
    filename: str, frame: int, layer_path: LayerPath | None, *, review: FrameReview | None = None,
    stored_colors: list[str] | None = None, slice_name: str | None = None,
) -> NextStep:
    if layer_path is None:
        return _next_step("get_sprite_info", when="choose a drawable layer in the project",
                          args={"filename": filename})

    args: dict[str, Any] = {"filename": filename}
    if review is not None:
        args["review"] = _review_target(review)

    if review is not None and review.cel is not None and review.cel.edit is not None:
        when = "modify a copy of cel.edit and pass maps=[cel.edit] with its palette"
    elif review is not None and any(cel.edit is not None for cel in review.cels):
        when = "supply maps with modified copies of the selected cels' non-null edit grids and palettes"
    else:
        example = sprite_map_example(layer_path, frame, stored_colors)
        if slice_name is not None:
            example["maps"][0]["slice_name"] = slice_name
        when = "Template only. Supply your own rows and character palette.\n" + json.dumps(
            {**args, **example}, ensure_ascii=False,
        )
    return _next_step("draw_sprite_maps", when=when, args=args, missing=("maps",))


def _review_target(review: FrameReview) -> dict[str, Any]:
    target = {
        "frame_index": review.frame, "region": review.region.model_dump(),
        "grid_mode": "none", "preview_scale": "auto",
    }
    if review.cel is not None:
        target["layer_name"] = review.cel.layer_name
    elif review.cels:
        target["layer_names"] = [cel.layer_name for cel in review.cels]
    if review.snapshot_id is not None:
        target["before_id"] = review.snapshot_id
    return target


def _reviewed_layer(review: FrameReview) -> LayerPath | None:
    if review.cel is not None:
        return review.cel.layer_name
    return next((cel.layer_name for cel in review.cels), None)


def _export_step(filename: str, frame: int) -> NextStep:
    return _next_step(
        "export_frame", when="supply output_filename to export the reviewed frame",
        args={"filename": filename, "frame_index": frame}, missing=("output_filename",),
    )


def _reference_steps(filename: str, size: dict[str, int]) -> list[NextStep]:
    return [
        _next_step(
            "create_canvas", when="supply a new native project path and choose the canvas dimensions",
            args=size, missing=("filename",) if size else ("filename", "width", "height"),
        ),
        _next_step(
            "review_contact_sheet", when="append other filenames to compare with this reference",
            args={"filenames": [filename]},
        ),
    ]


def _inline_review_next(
    review: FrameReview | ReviewFailure, requested: EditReview, filename: str, edited_layer: LayerPath | None = None,
) -> list[NextStep]:
    from .frame_review import ReviewFailure

    if isinstance(review, ReviewFailure):
        if review.preview_budget is not None and review.preview_budget.retry_preview_scale is not None:
            target = requested.model_dump(exclude_none=True, exclude={"save_preview_to"})
            target["preview_scale"] = review.preview_budget.retry_preview_scale
            return [_next_step(
                "review_frame", when="retry only the failed preview at the recommended scale",
                args={"filename": filename, **target},
            )]
        target = requested.model_dump(exclude_none=True, exclude={"save_preview_to", "before_id"})
        if review.preview_budget is not None:
            target.pop("region", None)
            return [_next_step(
                "review_frame", when="choose a smaller region and review separately without the previous baseline",
                args={"filename": filename, **target, "preview_scale": "auto"}, missing=("region",),
            )]
        return [_next_step(
            "review_frame", when="correct the failed inline review target and retry separately",
            args={"filename": filename, **target},
        )]

    layer = _reviewed_layer(review) or edited_layer
    return [
        _edit_target_next(filename, review.frame, layer, review=review),
        _export_step(filename, review.frame),
    ]


def _pixel_quality_next(report: PixelQualityReport) -> list[NextStep]:
    from .frame_review import EditReview

    region = report.region
    target: dict[str, Any] = {"filename": report.filename, "frame_index": report.frame}
    if report.layer_name is not None:
        target["layer_name"] = report.layer_name

    def review(when: str, **options: Any) -> NextStep:
        request = EditReview(frame_index=report.frame, preview_scale="auto", grid_mode="none", **options)
        args = {**target, **request.model_dump(exclude_unset=True)}
        if report.layer_name is not None:
            args["preview_mode"] = "layer"
        # A raw cel review also reads the composite, unlike a single-cel quality check.
        needs_crop = report.layer_name is not None and 2 * region.width * region.height > MAX_LAYER_REVIEW_PIXELS
        if not needs_crop:
            try:
                request.preview_layouts(region, parse_backgrounds(request.backgrounds), 1)
            except PreviewBudgetError:
                needs_crop = True
        if needs_crop:
            return _next_step("review_frame", when=f"choose a smaller region to {when}", args=args, missing=("region",))
        return _next_step("review_frame", when=when, args={**args, "region": region.model_dump()})

    steps = []
    if report.alpha is not None and report.alpha.semi_transparent:
        steps.append(review("check intended alpha on contrasting backgrounds", backgrounds=["dark", "light"]))
    if report.isolated is not None and report.isolated.count:
        steps.append(review("inspect same-color isolated opaque pixels to separate intentional highlights/tips from stray noise",
                            show_grid=True))
        if report.components is None:
            steps.append(_next_step(
                "inspect_pixel_quality",
                when="check non-transparent connected components to distinguish floating specks from attached accents",
                args={**target, "region": region.model_dump(), "checks": ["components"]},
            ))
        if report.source == "composite":
            steps.append(_next_step("get_sprite_info", when="identify the original cel before patching",
                                    args={"filename": report.filename}))
    if report.components is not None and report.components.count > 1:
        steps.append(review("inspect disconnected non-transparent islands and single-pixel specks", show_grid=True))
    if report.seams is not None and (report.seams.left_right.max_delta or report.seams.top_bottom.max_delta):
        steps.append(review("check the appearance of these tile edges in repetition", tile_preview=True))
    if report.symmetry is not None and report.symmetry.deviations:
        steps.append(review("check the silhouette near the reported extent deviations", diagnostic_views=["silhouette"]))
    return steps or [review("review the sampled artwork in context")]


def _model_shape(arguments: Mapping[str, Any], data: ModelCanvas | ModelReviewResult) -> dict[str, Any]:
    """Carry the reviewed geometry through the workflow independently of the active project."""
    shape: dict[str, Any] = {"minecraft_version": data.minecraft_version}
    if data.front_facing != "north":
        shape["front_facing"] = data.front_facing
    if data.model_path is not None:
        shape["model_path"] = data.model_path
        if arguments.get("resource_roots"):
            shape["resource_roots"] = list(arguments["resource_roots"])
        return shape

    shape["uv_mode"] = data.uv_mode
    if data.preset is not None:
        shape["preset"] = data.preset
    else:
        shape["elements"] = [
            box.model_dump(mode="json", by_alias=True, exclude_defaults=True) for box in arguments["elements"]
        ]
    return shape


def build_next_steps(
    tool_name: str, *, arguments: Mapping[str, Any], data: Any,
) -> list[NextStep]:
    """Suggest actions from the validated call and its completed receipt."""
    role = TOOL_CATALOG[tool_name].role
    if role == "terminal":
        return []

    if tool_name == "inspect_pixel_quality":
        return _pixel_quality_next(data)

    target_filename = getattr(data, "filename", None)
    if target_filename is None and "filename" in arguments:
        source = resolve_filename(arguments["filename"])
        if source:
            target_filename = resolve_path(source)

    if tool_name == "create_minecraft_block":
        slot = next(iter(data.slots))
        return [
            _edit_target_next(data.filename, 1, [slot, "base"], stored_colors=arguments.get("palette"), slice_name=slot),
            _next_step("review_minecraft_block", when="compare the texture net and both cube corners",
                       args={"filename": data.filename, "template": data.template}),
        ]

    if tool_name in ("create_minecraft_model", "update_minecraft_model"):
        slot = next(iter(data.slots))
        review_args = {"filename": data.filename, "uv_overlay": True}
        return [
            _edit_target_next(data.filename, 1, [slot, "base"], stored_colors=arguments.get("palette"), slice_name=slot),
            _next_step("review_minecraft_model", when="check the blockout, then inspect mapped textures against the UV overlay",
                       args=review_args),
        ]

    if tool_name == "create_canvas":
        return [
            _edit_target_next(data.filename, 1, data.first_image_layer, stored_colors=arguments.get("palette")),
            _next_step(
                "add_frames",
                when="choose how many frames to add for animation",
                args={"filename": data.filename}, missing=("count",),
            ),
        ]

    if tool_name == "create_layered_sprite":
        return [
            _next_step(
                "review_frame",
                when="visually inspect the created layered sprite",
                args={"filename": data.filename, "frame_index": 1, "preview_scale": "auto", "grid_mode": "none"},
            ),
            _edit_target_next(data.filename, 1, next(iter(data.layer_paths), None)),
        ]

    if tool_name == "import_image_as_layer":
        if data.overlap is None or not data.target.has_cel:
            return []
        return [_next_step(
            "review_frame",
            when="preview the imported layer pixels in the canvas overlap",
            args={
                "filename": data.filename,
                "frame_index": data.target.frame_index,
                "region": data.overlap.region.model_dump(),
                "layer_name": data.target.layer_path,
                "preview_mode": "layer",
                "preview_scale": "auto",
                "grid_mode": "none",
            },
        )]

    if tool_name == "copy_sprite":
        copied = data.files[0]
        return [
            _next_step(
                "review_frame",
                when="inspect the copied project",
                args={"filename": copied, "frame_index": 1},
            ),
            _edit_target_next(copied, 1, None),
        ]

    if tool_name == "export_slice_project":
        return [
            _next_step(
                "review_frame",
                when="inspect the extracted layered project",
                args={"filename": data.filename, "frame_index": 1, "preview_scale": "auto", "grid_mode": "none"},
            ),
            _export_step(data.filename, 1),
        ]

    if tool_name == "review_frame":
        filename, frame, region = data.filename, data.frame, data.region
        first_preview = data.previews[0]
        selections = data.cels if data.cel is None else [data.cel]
        has_source = first_preview.layer_name is None or any(
            cel.layer_name == first_preview.layer_name and cel.status != "missing_cel" for cel in selections
        )
        inspections = []
        area = region.width * region.height
        if has_source and area <= quality_pixel_limit(LARGE_REGION_CHECKS):
            quality_args = {"filename": filename, "frame_index": frame, "region": region.model_dump()}
            if first_preview.layer_name is not None:
                quality_args["layer_name"] = first_preview.layer_name
            when = "measure alpha, isolated colors, or outline values"
            if area > quality_pixel_limit(DEFAULT_QUALITY_CHECKS):
                quality_args["checks"] = list(LARGE_REGION_CHECKS)
                when = "measure alpha and connected components across the full region"
            inspections.append(_next_step("inspect_pixel_quality", when=when, args=quality_args))
        if is_raster_image(filename):
            size = {"width": region.width, "height": region.height}
            return [*_reference_steps(filename, size), *inspections]

        steps = [_edit_target_next(filename, frame, _reviewed_layer(data), review=data)]
        if data.snapshot_id:
            steps.append(_next_step(
                "review_frame", when="verify pixel changes against this baseline after editing",
                args={"filename": filename, **_review_target(data)},
            ))
        return [*steps, _export_step(filename, frame), *inspections]

    if tool_name == "review_contact_sheet":
        native_entries = dict.fromkeys(
            (entry.source, entry.frame) for entry in data.entries
            if not is_raster_image(entry.source) and not is_gif(entry.source)
        )
        return [
            _next_step("review_frame", when="choose a project frame from the comparison",
                       args={"filename": source, "frame_index": frame})
            for source, frame in native_entries
        ]

    if tool_name == "review_minecraft_model":
        steps = []
        warning = next(
            (item for item in data.diagnostics if item.code == "render_layer_mismatch"),
            None,
        )
        if warning is not None:
            slot = data.slots[warning.slot]
            if slot.source != "pack":
                inspect_file = slot.texture_file if slot.source == "png" and slot.texture_file else data.filename
                steps.append(_next_step(
                    "review_frame", when=f"inspect {warning.slot} before editing: {warning.message}",
                    args={"filename": inspect_file, "frame_index": 1, "region": slot.region.model_dump()},
                ))

        if data.spec_source == "embedded":
            base: dict[str, Any] = {"filename": data.filename}
            for key in ("uv_mode", "minecraft_version", "front_facing"):
                if arguments[key] is not None:
                    base[key] = arguments[key]
            if arguments["resource_roots"]:
                base["resource_roots"] = list(arguments["resource_roots"])
        else:
            shape = _model_shape(arguments, data)
            base = shape.copy()
            if data.filename != data.model_path and (arguments["filename"] or data.source_kind == "native"):
                base["filename"] = data.filename
        if arguments["textures"]:
            base["textures"] = {
                name: binding.model_dump(exclude_defaults=True) for name, binding in arguments["textures"].items()
            }
        again = {**base, "views": arguments["views"] or [], "backgrounds": data.backgrounds}
        if arguments["custom_views"]:
            again["custom_views"] = [
                view.model_dump(mode="json", exclude_none=True) for view in arguments["custom_views"]
            ]
        if arguments["uv_overlay"]:
            again["uv_overlay"] = True
        if arguments["uv_detail"] is not None:
            again["uv_detail"] = arguments["uv_detail"]
        if not arguments["include_default_corners"]:
            again["include_default_corners"] = False
        if arguments["bare"]:
            again["bare"] = True
        if arguments["panel_size"] is not None:
            again["panel_size"] = arguments["panel_size"]
        steps.append(_next_step("review_minecraft_model", when="compare the model after edits", args=again))

        if data.model_path is not None:
            if data.source_kind == "native":
                by_dir: dict[str, list[tuple[str | None, str]]] = {}
                for slot in data.slots.values():
                    # Static slice delivery samples the visible composite, never an isolated group.
                    if slot.source != "native" or not slot.texture_file or slot.group is not None:
                        continue
                    target = Path(slot.texture_file)
                    by_dir.setdefault(str(target.parent), []).append((slot.slice_name, target.name))
                for output_dir, entries in by_dir.items():
                    if all(slice_name is not None for slice_name, _ in entries):
                        steps.append(_next_step(
                            "export_static_textures",
                            when="preview PNG updates for edited model slots without changing existing model JSON or blockstates",
                            args={
                                "filename": data.filename,
                                "slice_names": [slice_name for slice_name, _ in entries],
                                "filenames": [leaf for _, leaf in entries],
                                "output_directory": output_dir,
                                "dry_run": True,
                                "overwrite": "textures",
                            },
                        ))
                    elif len(entries) == 1 and entries[0][0] is None:
                        steps.append(_next_step(
                            "export_static_textures",
                            when="preview the updated PNG texture without changing existing model JSON or blockstates",
                            args={
                                "filename": data.filename,
                                "frame_index": 1,
                                "filenames": [entries[0][1]],
                                "output_directory": output_dir,
                                "dry_run": True,
                                "overwrite": "textures",
                            },
                        ))
            elif data.source_kind == "pack":
                steps.append(_next_step(
                    "create_minecraft_model",
                    when="create an editable layered project from this model with named slices, imported PNGs and a hidden UV guide",
                    args=_model_shape(arguments, data),
                    missing=("filename",),
                ))
            return steps

        export_args = {key: value for key, value in base.items() if key != "resource_roots"}
        steps.append(_next_step(
            "export_minecraft_model", when="preview model, textures and blockstate before writing",
            args={**export_args, "dry_run": True}, missing=("block_id", "output_directory"),
        ))
        return steps

    if tool_name == "review_minecraft_block":
        base = {"filename": data.filename, "template": data.template, "minecraft_version": data.minecraft_version}
        steps = []
        if data.template == "cube_all" and any(item.code == "non_opaque" for item in data.diagnostics):
            model = {"filename": data.filename, "minecraft_version": data.minecraft_version}
            if data.source_kind == "native":
                model["textures"] = {"all": {"group": "all"}}
            steps.append(_next_step(
                "review_minecraft_model", when="preview intentional holes or glass with automatic Alpha blending",
                args=model,
            ))
        warning = next((item for item in data.diagnostics if item.level == "warning"), None)
        if warning is not None:
            region = data.slots[warning.slot].model_dump()
            steps.append(_next_step(
                "review_frame", when=f"inspect {warning.slot}: {warning.message}",
                args={"filename": data.filename, "frame_index": 1, "region": region},
            ))
        steps.append(_next_step(
            "review_minecraft_block", when="inspect repetition, corners and seam differences",
            args={**base, "wall_modes": ["tile", "array"], "seam_preview": True},
        ))
        if data.source_kind == "native":
            pattern = "{stem}.png" if data.template == "cube_all" else "{stem}_{slice_name}.png"
            steps.extend([
                _next_step("export_static_textures", when="preview PNG updates in the texture directory, keeping JSON",
                           args={"filename": data.filename, "block_template": data.template,
                                 "filename_pattern": pattern, "dry_run": True}, missing=("output_directory",)),
                _next_step("export_minecraft_block", when="preview textures, face bindings and default state in the mod root",
                           args={**base, "dry_run": True}, missing=("block_id", "output_directory")),
            ])
        else:
            steps.append(_next_step("create_minecraft_block", when="create an editable project for this texture",
                                    args={"template": "cube_all", "face_size": data.face_size}, missing=("filename",)))
        return steps

    if tool_name == "review_minecraft_plant":
        steps: list[NextStep] = []
        semi_stage = next((stage for stage in data.stages if stage.semi_transparent_pixels > 0), None)
        if semi_stage is not None:
            steps.append(_next_step(
                "review_frame",
                when="inspect semi-transparent pixels against dark and light backgrounds before cutout export",
                args={
                    "filename": data.filename,
                    "frame_index": semi_stage.frame_index,
                    "backgrounds": ["dark", "light"],
                    "preview_scale": "auto",
                    "grid_mode": "none",
                },
            ))

        if len(data.stages) > 1:
            problem_diag = next(
                (item for item in data.diagnostics if item.code in ("empty_frame", "semi_transparent_pixels", "bottom_gap")),
                None,
            )
            if problem_diag is not None:
                steps.append(_next_step(
                    "review_minecraft_plant",
                    when="inspect the flagged stage alone across all four orthographic views",
                    args={
                        "filename": data.filename,
                        "minecraft_version": data.minecraft_version,
                        "frame_index": problem_diag.frame_index,
                        "model_templates": list(data.model_templates),
                    },
                ))

        if data.source_kind == "native":
            export_args: dict[str, Any] = {
                "filename": data.filename,
                "minecraft_version": data.minecraft_version,
            }
            for field in ("frame_index", "tag_name", "age_ranges"):
                if arguments[field] is not None and arguments[field] != "":
                    export_args[field] = arguments[field]
            if data.growth_property is not None and data.growth_property != "age":
                export_args["growth_property"] = data.growth_property

            selected = {key: export_args[key] for key in ("filename", "frame_index", "tag_name") if key in export_args}
            steps.append(_next_step(
                "export_static_textures",
                when="preview only static PNG changes in the texture directory, preserving existing models and states",
                args={**selected, "dry_run": True}, missing=("output_directory", "filename_pattern"),
            ))
            export_args["dry_run"] = True
            if len(data.model_templates) == 1:
                export_args["model_template"] = data.model_templates[0]
                steps.append(_next_step(
                    "export_minecraft_plant",
                    when="preview all variants, textures and models for one block in the mod resource root",
                    args=export_args,
                    missing=("block_id", "output_directory"),
                ))
            else:
                steps.append(_next_step(
                    "export_minecraft_plant",
                    when="choose model_template ('cross' or 'crop') to preview all variants and assets for one block in the mod resource root",
                    args=export_args,
                    missing=("model_template", "block_id", "output_directory"),
                ))
        else:
            steps.append(_next_step(
                "create_canvas",
                when="start an editable native project at this canvas size before exporting plant assets",
                args={"width": data.canvas_size, "height": data.canvas_size},
                missing=("filename",),
            ))
        return steps

    if tool_name in ("merge_sprites_as_frames", "copy_layers_between_sprites"):
        frames = list(dict.fromkeys(transfer.target_frame for transfer in data.transfers))
        return [
            _next_step("review_contact_sheet", when="compare the destination frames",
                       args={"filename": data.filename, "frame_indices": frames[start:start + MAX_SHEET_ITEMS]})
            for start in range(0, len(frames), MAX_SHEET_ITEMS)
        ]

    if tool_name == "set_tag":
        frames = list(dict.fromkeys([arguments["from_frame"], arguments["to_frame"]]))
        return [
            _next_step("review_contact_sheet", when="review tagged animation keyframes",
                       args={"filename": target_filename, "frame_indices": frames}),
            NextStep(tool="search_tools", step=0, when="find how to export layer groups or slices as GIFs",
                     args={"query": "export_animation_gifs", "detail": "call", "limit": 1}),
        ]

    if tool_name in ("run_lua_script", "draw_sprite_maps") and arguments["review"] is not None:
        edited_layer = next(iter(data.layer_paths), None) if tool_name == "draw_sprite_maps" else None
        return _inline_review_next(data.review, arguments["review"], data.filename, edited_layer)

    if tool_name == "run_lua_script":
        if not target_filename:
            return []
        return [_next_step("get_sprite_info", when="identify frames and layers after running the script",
                           args={"filename": target_filename})]

    if role == "inspect":
        if target_filename and is_raster_image(target_filename):
            return _reference_steps(target_filename, {})
        if tool_name == "inspect_gif":
            return [_next_step("review_contact_sheet", when="preview decoded GIF frames",
                               args={"filenames": [data.filename]})]

        steps = []
        if tool_name == "get_sprite_info" and data["color_mode"] == "rgb":
            image_layer = next((layer["path"] for layer in data["layers"] if layer["type"] == "image"), None)
            if image_layer is not None:
                steps.append(_edit_target_next(target_filename, 1, image_layer))
            else:
                steps.append(_next_step("add_layer", when="name a new drawable image layer",
                                        args={"filename": target_filename}, missing=("layer_name",)))
        elif tool_name == "get_sprite_map" and data["source"] == "cel" and not data["lossy"]:
            layer = json.dumps(data["layer"], ensure_ascii=False)
            steps.append(_next_step(
                "draw_sprite_maps", when=f"reuse rows, palette, transparent, x and y in maps for layer_name={layer}, "
                                         f"frame_index={data['frame']}", args={"filename": target_filename}, missing=("maps",),
            ))
        elif tool_name != "get_sprite_info":
            steps.append(_next_step("get_sprite_info", when="identify layers and frames before editing",
                                    args={"filename": target_filename}))

        frame = arguments.get("frame_index", arguments.get("start_frame", 1))
        if tool_name == "compare_frames":
            frame = data["frame_b"]
        steps.append(_next_step("review_frame", when="visually preview the frame",
                                args={"filename": target_filename, "frame_index": frame}))
        return steps

    if tool_name in ("generate_color_ramp", "list_palette_presets"):
        palette = {"palette": data} if tool_name == "generate_color_ramp" else {}
        return [_next_step(
            "create_canvas", when="choose a project path and dimensions for this palette",
            args=palette, missing=("filename", "width", "height"),
        )]

    if tool_name == "list_text_fonts":
        return [_next_step("measure_text", when="choose the text and font to measure",
                           args={}, missing=("text", "font"))]

    if tool_name == "measure_text":
        return [_next_step(
            "draw_text", when="choose a project, layer, frame and position for the measured text",
            args=dict(arguments), missing=("filename", "layer_name", "frame_index", "x", "y"),
        )]

    if tool_name == "list_convolution_matrices":
        return [_next_step("get_sprite_info", when="select a native project to filter",
                           args={}, missing=("filename",))]

    if tool_name == "start_preview_server":
        return [_next_step("stop_preview_server", when="stop the preview server when done",
                           args={"port": data.port})]

    if tool_name == "add_group":
        return [_next_step("add_layer", when="name a new image layer in this group",
                           args={"filename": data.filename, "group": data.layer_paths[0]}, missing=("layer_name",))]

    if tool_name == "add_layer":
        return [_edit_target_next(data.filename, 1, data.layer_paths[0])]

    frame = getattr(data, "frame", None)
    if frame is None:
        frame = arguments.get("frame_index", arguments.get("start_frame"))
    if frame is None or tool_name == "delete_frame":
        return [_next_step("get_sprite_info", when="choose a frame to review", args={"filename": target_filename})]

    return [
        _next_step("review_frame", when="inspect the edited frame",
                   args={"filename": target_filename, "frame_index": frame, "preview_scale": "auto", "grid_mode": "none"}),
        _export_step(target_filename, frame),
    ]
