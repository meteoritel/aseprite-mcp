"""MCP entry points for frame and contact-sheet review."""

from asyncio import to_thread
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
import tempfile
from typing import Annotated, Any, Literal
import uuid

from PIL import Image
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import AfterValidator, Field, StrictInt

from ..core.contracts import (
    MAX_SHEET_ITEMS, ContractModel, FrameIndex, LayerRef, NextStep, NonEmptyStr, Palette, Region, ToolOutput,
    unique_items,
)
from ..core.concurrency import Reservation, path_locks, resource_locks
from ..core.sheets import LabelScale, SheetText, parse_backgrounds
from ..core.file_publication import (
    FileCondition, FileReplacement, check_paths, input_file, observe_target, publish_files, read_file,
)
from ..core.frame_review import (
    DiagnosticViews, FrameReview, FrameReviewOptions, FrameReviewSnapshot, GridMode, PreviewMode, ReviewBackgrounds, ReviewLayers,
    frame_review_steps, prepare_frame_review, publish_preview, render_frame_review, resolve_save_preview_path,
)
from ..core.gif import is_gif, open_gif
from ..core.image_read import is_raster_image
from ..core.minecraft.block import BlockTemplate, load_block
from ..core.static_textures import TextureDiagnostic
from ..core.minecraft.block_render import PageKind, WallMode, render_block_pages
from ..core.minecraft.custom_block import Bindings, Elements, ModelPreset, UVDetail, format_uv_mappings
from ..core.minecraft.custom_block_render import CameraAngleSpec, ModelPreviewPanel, render_model_pages
from ..core.minecraft.geometry import FaceDirection, HorizontalFacing, UVMode
from ..core.minecraft.model_spec import ModelRequest, resolve_model_input
from ..core.minecraft.model_textures import ModelReport, load_model
from ..core.minecraft.render import ModelView
from ..core.minecraft.seams import EdgeComparison, compare_seams
from ..core.minecraft.plant import (
    DEFAULT_MODEL_TEMPLATES,
    MULTI_STAGE_DEFAULT_VIEWS,
    SINGLE_STAGE_DEFAULT_VIEWS,
    AgeRange,
    PlantDiagnostic,
    PlantGround,
    PlantModelName,
    PlantModelSelection,
    PlantView,
    PlantViewSelection,
    build_plant_model,
    is_png_path,
    load_plant_source,
)
from ..core.minecraft.plant_render import (
    RenderedPreviewPage, load_ground_textures, render_plant_review_sheets, resolve_ground_files, resolve_ground_kind,
)
from ..core.minecraft.version import DEFAULT_MINECRAFT_VERSION, resolve_minecraft_version
from ..core.operations import run_operation
from ..core.pixel_metrics import Coordinate, SeamReport
from ..core.preview_render import (
    LayoutAdjustmentReason, PreviewScale, SheetOverflowPolicy, SheetScale, ThumbnailSize,
    measure_sheet_titles, plan_contact_sheet,
)
from ..core.region_read import MAX_REGION_PIXELS
from ..core.session import Session
from ..core.state import get_review_directory, prepare_filename, preview_png_path, resolve_filename
from ..core.workflow import next_step, safe_next


class ContactSheetEntry(ContractModel):
    label: str
    display_label: str
    source: str
    frame: int
    slice_name: str | None = None
    width: int
    height: int
    effective_scale: int | float
    content_boxes: list[Region] = Field(description="Scaled artwork rectangles in PNG pixels, in background order, excluding rulers and borders.")


class ContactSheetReview(ContractModel):
    entries: list[ContactSheetEntry]
    backgrounds: list[str]
    preview_png: str
    saved_preview_png: str | None = None
    preview_scale: int | float | None = Field(description="Common scale factor, null for mixed scales. See entries[].effective_scale.")
    preview_width: int
    preview_height: int
    columns: int
    requested_columns: int | None = None
    requested_scale: int | float | Literal["auto"] | None = None
    layout_adjustment_reason: LayoutAdjustmentReason | None = None
    preview_lifetime: Literal["session"] = "session"


class PlantReviewStage(ContractModel):
    label: str
    frame_index: int
    stage_index: int
    age_range: list[int] | None = None
    visible_bounds: Region | None = None
    bottom_gap: int
    semi_transparent_pixels: int
    semi_transparent_samples: list[Coordinate]


class _SavedSheet(ContractModel):
    preview_png: str
    saved_preview_png: str | None = None
    width: int
    height: int


def _reserve_first_page(locks: Reservation, path: Path | None) -> FileCondition | None:
    if path is None:
        return None
    locks.reserve(writes=[path])
    return observe_target(path, "save_preview_to[page 1]")


def _review_texture(filename: str) -> tuple[FileCondition, bytes | None]:
    if is_png_path(filename):
        return read_file(Path(filename), "filename")
    return input_file(Path(filename), "filename"), None


async def _publish_sheets(
    images: list[Image.Image], destinations: list[Path | None], inputs: list[FileCondition],
    first_page: FileCondition | None,
) -> tuple[list[_SavedSheet], list[bytes]]:
    targets = [path for path in destinations if path is not None]
    async with resource_locks.acquire(path_locks(writes=targets)):
        conditions: list[FileCondition | None] = []
        for page, path in enumerate(destinations, start=1):
            if path is None:
                conditions.append(None)
            elif first_page is not None and path == first_page.path:
                conditions.append(first_page)
            else:
                conditions.append(observe_target(path, f"save_preview_to[page {page}]"))
        outputs = [condition for condition in conditions if condition is not None]
        check_paths(inputs, outputs)
        review_dir = Path(get_review_directory())
        session_paths = []
        previews = []
        png_bytes = []
        replacements = []
        try:
            for image, destination, condition in zip(images, destinations, conditions, strict=True):
                session_png = review_dir / f"minecraft-{uuid.uuid4().hex}.png"
                session_paths.append(session_png)
                image.save(session_png)
                if condition is not None:
                    replacements.append(FileReplacement(session_png, condition))
                png_bytes.append(session_png.read_bytes())
                previews.append(_SavedSheet(
                    preview_png=str(session_png), saved_preview_png=str(destination) if destination else None,
                    width=image.width, height=image.height,
                ))
            if replacements:
                publish_files(replacements, inputs=inputs)
        except BaseException:
            for path in session_paths:
                path.unlink(missing_ok=True)
            raise
        return previews, png_bytes


class PlantPreviewArtifact(_SavedSheet):
    views: list[str]
    cell_size: int
    source_scale: float | None
    kind: Literal["overview", "cluster"]
    page: int | None = None
    stage_indices: list[int]
    frame_indices: list[int]


class PlantReviewResult(ContractModel):
    age_source: Literal["explicit", "inferred", "none"]
    preview_model: Literal["template"] = "template"
    label_warning: str | None = None
    filename: str
    source_kind: Literal["native", "png"]
    minecraft_version: str
    resource_pack_format: int
    model_templates: list[PlantModelName]
    views: list[PlantView]
    ground: PlantGround
    growth_property: str | None = None
    canvas_size: int
    stages: list[PlantReviewStage]
    previews: list[PlantPreviewArtifact]
    diagnostics: list[PlantDiagnostic]
    preview_lifetime: Literal["session"] = "session"


def _resolve_resource_root(locks: Reservation, resource_root: str) -> Path | None:
    if not resource_root:
        return None
    resolved = Path(locks.source(resource_root, anchor=False))
    if not resolved.is_dir():
        raise ToolError(f"resource_root must be an existing directory: {resolved}")
    return resolved


def textured_scale(cell_size: int, canvas_size: int) -> float:
    ratio = (cell_size - 8) / canvas_size
    return float(int(ratio)) if ratio >= 1 else ratio


def _plant_save_targets(save_target: Path | None, pages: list[RenderedPreviewPage]) -> list[Path | None]:
    if save_target is None:
        return [None] * len(pages)
    if len(pages) == 1:
        return [save_target]
    overview_count = sum(1 for page in pages if page.kind == "overview")
    targets: list[Path | None] = []
    for page in pages:
        if page.kind == "cluster":
            targets.append(save_target.with_name(f"{save_target.stem}-cluster{save_target.suffix}"))
        elif overview_count == 1:
            targets.append(save_target)
        else:
            targets.append(save_target.with_name(f"{save_target.stem}-page{page.page}{save_target.suffix}"))
    return targets


def _plant_review_next(
    data: PlantReviewResult,
    *,
    frame_index: int | None,
    tag_name: str,
    age_ranges: list[AgeRange] | None,
) -> list[NextStep]:
    steps: list[NextStep] = []
    semi_stage = next((stage for stage in data.stages if stage.semi_transparent_pixels > 0), None)
    if semi_stage is not None:
        steps.append(next_step(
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
            steps.append(next_step(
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
        for field, value in (("frame_index", frame_index), ("tag_name", tag_name), ("age_ranges", age_ranges)):
            if value is not None and value != "":
                export_args[field] = value
        if data.growth_property is not None and data.growth_property != "age":
            export_args["growth_property"] = data.growth_property

        selected = {key: export_args[key] for key in ("filename", "frame_index", "tag_name") if key in export_args}
        steps.append(next_step(
            "export_static_textures",
            when="preview only static PNG changes in the texture directory, preserving existing models and states",
            args={**selected, "dry_run": True},
            missing=("output_directory", "filename_pattern"),
        ))
        export_args["dry_run"] = True
        if len(data.model_templates) == 1:
            export_args["model_template"] = data.model_templates[0]
            steps.append(next_step(
                "export_minecraft_plant",
                when="preview all variants, textures and models for one block in the mod resource root",
                args=export_args,
                missing=("block_id", "output_directory"),
            ))
        else:
            steps.append(next_step(
                "export_minecraft_plant",
                when="choose model_template ('cross' or 'crop') to preview all variants and assets for one block in the mod resource root",
                args=export_args,
                missing=("model_template", "block_id", "output_directory"),
            ))
    else:
        steps.append(next_step(
            "create_canvas",
            when="start an editable native project at this canvas size before exporting plant assets",
            args={"width": data.canvas_size, "height": data.canvas_size},
            missing=("filename",),
        ))
    return steps


def _model_review_next(
    receipt: "ModelReviewResult",
    *,
    replay_args: dict[str, Any],
    textures: Bindings | None,
    views: list[ModelView] | None,
    custom_views: list[CameraAngleSpec] | None,
    uv_overlay: bool,
    uv_detail: UVDetail | None,
    include_default_corners: bool,
    bare: bool,
    panel_size: int | None,
) -> list[NextStep]:
    steps: list[NextStep] = []
    warning = next(
        (item for item in receipt.diagnostics if item.code == "render_layer_mismatch"),
        None,
    )
    if warning is not None:
        slot = receipt.slots[warning.slot]
        if slot.source != "pack":
            inspect_file = slot.texture_file if slot.source == "png" and slot.texture_file else receipt.filename
            steps.append(next_step(
                "review_frame",
                when=f"inspect {warning.slot} before editing: {warning.message}",
                args={"filename": inspect_file, "frame_index": 1, "region": slot.region.model_dump(), "grid_mode": "none"},
            ))

    base = replay_args.copy()
    if textures:
        base["textures"] = {
            name: binding.model_dump(exclude_defaults=True) for name, binding in textures.items()
        }
    again: dict[str, Any] = {**base, "views": views or [], "backgrounds": receipt.backgrounds}
    if custom_views:
        again["custom_views"] = [
            view.model_dump(mode="json", exclude_none=True) for view in custom_views
        ]
    if uv_overlay:
        again["uv_overlay"] = True
    if uv_detail is not None:
        again["uv_detail"] = uv_detail
    if not include_default_corners:
        again["include_default_corners"] = False
    if bare:
        again["bare"] = True
    if panel_size is not None:
        again["panel_size"] = panel_size
    steps.append(next_step("review_minecraft_model", when="compare the model after edits", args=again))

    if receipt.model_path is not None:
        if receipt.source_kind == "native":
            by_dir: dict[str, list[tuple[str | None, str]]] = {}
            for slot in receipt.slots.values():
                # Static slice delivery samples the visible composite, never an isolated group.
                if slot.source != "native" or not slot.texture_file or slot.group is not None:
                    continue
                target = Path(slot.texture_file)
                by_dir.setdefault(str(target.parent), []).append((slot.slice_name, target.name))
            for output_dir, entries in by_dir.items():
                if all(slice_name is not None for slice_name, _ in entries):
                    steps.append(next_step(
                        "export_static_textures",
                        when="preview PNG updates for edited model slots without changing existing model JSON or blockstates",
                        args={
                            "filename": receipt.filename,
                            "slice_names": [slice_name for slice_name, _ in entries],
                            "filenames": [leaf for _, leaf in entries],
                            "output_directory": output_dir,
                            "dry_run": True,
                            "overwrite": "textures",
                        },
                    ))
                elif len(entries) == 1 and entries[0][0] is None:
                    steps.append(next_step(
                        "export_static_textures",
                        when="preview the updated PNG texture without changing existing model JSON or blockstates",
                        args={
                            "filename": receipt.filename,
                            "frame_index": 1,
                            "filenames": [entries[0][1]],
                            "output_directory": output_dir,
                            "dry_run": True,
                            "overwrite": "textures",
                        },
                    ))
        elif receipt.source_kind == "pack":
            steps.append(next_step(
                "create_minecraft_model",
                when="create an editable layered project from this model with named slices, imported PNGs and a hidden UV guide",
                args=replay_args,
                missing=("filename",),
            ))
        return steps

    steps.append(next_step(
        "export_minecraft_model",
        when="preview model, textures and blockstate before writing",
        args={**base, "dry_run": True},
        missing=("block_id", "output_directory"),
    ))
    return steps


def _block_review_next(receipt: "BlockReviewResult") -> list[NextStep]:
    base = {"filename": receipt.filename, "template": receipt.template, "minecraft_version": receipt.minecraft_version}
    steps: list[NextStep] = []
    if receipt.template == "cube_all" and any(item.code == "non_opaque" for item in receipt.diagnostics):
        model: dict[str, Any] = {"filename": receipt.filename, "minecraft_version": receipt.minecraft_version}
        if receipt.source_kind == "native":
            model["textures"] = {"all": {"group": "all"}}
        steps.append(next_step(
            "review_minecraft_model",
            when="preview intentional holes or glass with automatic Alpha blending",
            args=model,
        ))
    warning = next((item for item in receipt.diagnostics if item.level == "warning"), None)
    if warning is not None:
        region = receipt.slots[warning.slot].model_dump()
        steps.append(next_step(
            "review_frame",
            when=f"inspect {warning.slot}: {warning.message}",
            args={"filename": receipt.filename, "frame_index": 1, "region": region, "grid_mode": "none"},
        ))
    steps.append(next_step(
        "review_minecraft_block",
        when="inspect repetition, corners and seam differences",
        args={**base, "wall_modes": ["tile", "array"], "seam_preview": True},
    ))
    if receipt.source_kind == "native":
        pattern = "{stem}.png" if receipt.template == "cube_all" else "{stem}_{slice_name}.png"
        steps.extend([
            next_step(
                "export_static_textures",
                when="preview PNG updates in the texture directory, keeping JSON",
                args={"filename": receipt.filename, "block_template": receipt.template,
                      "filename_pattern": pattern, "dry_run": True},
                missing=("output_directory",),
            ),
            next_step(
                "export_minecraft_block",
                when="preview textures, face bindings and default state in the mod root",
                args={**base, "dry_run": True},
                missing=("block_id", "output_directory"),
            ),
        ])
    else:
        steps.append(next_step(
            "create_minecraft_block",
            when="create an editable project for this texture",
            args={"template": "cube_all", "face_size": receipt.face_size},
            missing=("filename",),
        ))
    return steps


def _contact_sheet_next(data: ContactSheetReview) -> list[NextStep]:
    native_entries = dict.fromkeys(
        (entry.source, entry.frame) for entry in data.entries
        if not is_raster_image(entry.source) and not is_gif(entry.source)
    )
    return [
        next_step(
            "review_frame",
            when="choose a project frame from the comparison",
            args={"filename": source, "frame_index": frame, "grid_mode": "none"},
        )
        for source, frame in native_entries
    ]


async def review_minecraft_plant(
    *,
    filename: str = "",
    minecraft_version: str = DEFAULT_MINECRAFT_VERSION,
    frame_index: FrameIndex | None = None,
    tag_name: str = "",
    age_ranges: list[AgeRange] | None = None,
    stage_labels: list[Annotated[str, Field(min_length=1)]] | None = None,
    label_font: str | None = None,
    label_scale: LabelScale = 1.0,
    growth_property: str = "age",
    model_templates: PlantModelSelection | None = None,
    views: PlantViewSelection | None = None,
    ground: PlantGround = "auto",
    cluster: bool = False,
    cluster_frame_index: FrameIndex | None = None,
    resource_root: str = "",
    save_preview_to: str = "",
) -> ToolOutput[PlantReviewResult]:
    """Render 3D orthographic previews of single-block Minecraft Java plants or crop growth stages.

    Reads visible composited square frames from a native project or a single external PNG.
    Compares vanilla cross and crop block templates side by side by default, using the target
    version's cutout transparency and geometry rules without modifying the source project.

    Args:
        filename: Native .aseprite/.ase project (defaults to active) or read-only square .png.
        minecraft_version: Verified Minecraft Java Edition release version (default '1.21.1').
        frame_index: 1-based source frame to inspect alone.
        tag_name: Animation tag covering growth stages left-to-right (ignores playback direction and durations).
        stage_labels: Ordered names for selected stages. Only explicit age ranges appear on the sheet.
        label_font: Optional TrueType/OpenType name or path. Defaults to built-in English text.
        label_scale: Label size multiplier, independent of preview scale.
        age_ranges: Optional inclusive integer [start, end] growth age ranges, one per selected frame.
        growth_property: Integer blockstate property name for multi-stage plants (default 'age').
        model_templates: Plant templates to render, from ['cross', 'crop']. Defaults to both ['cross', 'crop'].
        views: Camera views from ['isometric', 'front', 'side', 'top']. Defaults to all four for one stage or ['isometric'] for multiple stages.
        ground: Supporting block: 'auto' (cross->grass_block, crop->farmland), 'grass_block', 'farmland', 'dirt', or 'none'.
        cluster: Also render a separate 3x3 cluster planting sheet (default False).
        cluster_frame_index: 1-based source frame for the cluster sheet (defaults to the last selected frame; requires cluster=true).
        resource_root: Optional unpacked local resource directory supplying ground block textures.
        save_preview_to: Optional persistent PNG path; multi-image reviews derive numbered/cluster sibling names.
    """
    resolved_version = resolve_minecraft_version(minecraft_version, feature="plant")
    selected_model_names = list(DEFAULT_MODEL_TEMPLATES) if model_templates is None else model_templates
    models = [build_plant_model(name) for name in selected_model_names]

    if cluster_frame_index is not None and not cluster:
        raise ToolError("cluster_frame_index requires cluster=true")

    save_target = (
        preview_png_path(prepare_filename(save_preview_to, must_exist=False, anchor=False))
        if save_preview_to else None
    )
    kinds = {model.name: resolve_ground_kind(ground, model) for model in models}

    async def prepare(locks: Reservation):
        path = locks.source(filename, anchor=not is_png_path(filename))
        first_page = _reserve_first_page(locks, save_target)
        root = _resolve_resource_root(locks, resource_root)
        files = {
            kind: resolve_ground_files(locks, kind, root) if root is not None else None
            for kind in dict.fromkeys(kinds.values()) if kind is not None
        }
        return path, files, first_page

    async with resource_locks.prepare(prepare) as (resolved_filename, files, first_page):
        project, png = _review_texture(resolved_filename)
        textures = {kind: load_ground_textures(kind, paths) for kind, paths in files.items()}
        ground_by_model = {name: textures[kind] if kind is not None else None for name, kind in kinds.items()}
        source = await load_plant_source(
            project, png=png, frame_index=frame_index, tag_name=tag_name,
            age_ranges=age_ranges, growth_property=growth_property,
        )
        inputs = [project]
        for texture in textures.values():
            inputs.extend(texture.inputs)

    selected_views = (
        list[PlantView](views)
        if views is not None
        else list[PlantView](SINGLE_STAGE_DEFAULT_VIEWS if len(source.stages) == 1 else MULTI_STAGE_DEFAULT_VIEWS)
    )

    cluster_stage = None
    if cluster:
        if cluster_frame_index is None:
            cluster_stage = source.stages[-1]
        else:
            cluster_stage = next((stage for stage in source.stages if stage.frame_index == cluster_frame_index), None)
            if cluster_stage is None:
                available_frames = [stage.frame_index for stage in source.stages]
                raise ToolError(
                    f"cluster_frame_index {cluster_frame_index} is not among the selected frames {available_frames}"
                )

    if stage_labels is not None and len(stage_labels) != len(source.stages):
        raise ToolError("stage_labels must match the number of selected stages")
    labels = stage_labels or [f"Stage {s.stage_index}" for s in source.stages]
    text = SheetText.load(label_font, label_scale, labels)
    missing = text.missing
    pages = render_plant_review_sheets(
        source,
        models,
        selected_views,
        ground_by_model=ground_by_model,
        cluster=cluster,
        cluster_stage=cluster_stage,
        text=text, labels=() if missing else stage_labels or (), explicit_ages=age_ranges is not None,
        minecraft_version=resolved_version.version,
    )
    save_paths = _plant_save_targets(save_target, pages)
    saved, png_bytes = await _publish_sheets([page.image for page in pages], save_paths, inputs, first_page)
    previews = [
        PlantPreviewArtifact(
            **artifact.model_dump(), kind=page.kind, page=page.page, views=list(page.views),
            cell_size=page.cell_size,
            source_scale=textured_scale(page.cell_size, source.canvas_size) if page.kind == "overview" else None,
            stage_indices=list(page.stage_indices), frame_indices=list(page.frame_indices),
        )
        for artifact, page in zip(saved, pages, strict=True)
    ]

    stage_reports = [
        PlantReviewStage(
            label=labels[stage.stage_index],
            frame_index=stage.frame_index,
            stage_index=stage.stage_index,
            age_range=list(stage.age_range) if stage.age_range is not None else None,
            visible_bounds=stage.metrics.visible_bounds,
            bottom_gap=stage.metrics.bottom_gap,
            semi_transparent_pixels=stage.metrics.semi_transparent_pixels,
            semi_transparent_samples=list(stage.metrics.semi_transparent_samples),
        )
        for stage in source.stages
    ]

    age_source = "inferred" if source.growth_property else "none"
    data = PlantReviewResult(
        age_source="explicit" if age_ranges is not None else age_source,
        label_warning=f"Missing glyphs {missing!r}. Using stage numbers. Supply label_font." if missing else None,
        filename=resolved_filename,
        source_kind=source.source_kind,
        minecraft_version=resolved_version.version,
        resource_pack_format=resolved_version.resource_pack_format,
        model_templates=selected_model_names,
        views=selected_views,
        ground=ground,
        growth_property=source.growth_property,
        canvas_size=source.canvas_size,
        stages=stage_reports,
        previews=previews,
        diagnostics=list(source.diagnostics),
    )

    warnings = sum(1 for item in source.diagnostics if item.level == "warning")
    infos = sum(1 for item in source.diagnostics if item.level == "info")
    summary = (
        f"Minecraft {resolved_version.version} plant review ({', '.join(selected_model_names)}; "
        f"{len(stage_reports)} stage(s); {len(previews)} preview image(s))"
    )
    if warnings or infos:
        summary += f" [{warnings} warning(s), {infos} info]"

    if data.label_warning:
        summary += " " + data.label_warning

    return ToolOutput(
        summary=summary,
        data=data,
        next=safe_next(_plant_review_next, data, frame_index=frame_index, tag_name=tag_name, age_ranges=age_ranges),
        pngs=png_bytes,
    )


class BlockPreviewArtifact(_SavedSheet):
    background: str
    kind: PageKind
    page: int
    slots: list[str]
    views: list[str]
    scale: float


class BlockReviewResult(ContractModel):
    label_warning: str | None = None
    filename: str
    source_kind: Literal["native", "png"]
    template: BlockTemplate
    face_size: int
    minecraft_version: str
    resource_pack_format: int
    slots: dict[str, Region]
    faces: dict[str, str]
    previews: list[BlockPreviewArtifact]
    preview_lifetime: Literal["session"] = "session"
    tile_seams: dict[str, SeamReport]
    edge_seams: list[EdgeComparison]
    diagnostics: list[TextureDiagnostic]


BlockViews = Annotated[list[FaceDirection], Field(json_schema_extra={"uniqueItems": True}), AfterValidator(unique_items)]
ModelViews = Annotated[list[ModelView], Field(json_schema_extra={"uniqueItems": True}), AfterValidator(unique_items)]
WallModes = Annotated[list[WallMode], Field(json_schema_extra={"uniqueItems": True}), AfterValidator(unique_items)]


class ModelPreviewArtifact(_SavedSheet):
    kind: Literal["views", "uv_overlay"] = "views"
    views: list[str]
    cell_size: int
    panels: list[ModelPreviewPanel]


class ModelReviewResult(ModelReport):
    backgrounds: list[str]
    previews: list[ModelPreviewArtifact]
    preview_lifetime: Literal["session"] = "session"


async def review_minecraft_model(
    *, filename: str = "", preset: ModelPreset | None = None, elements: Elements | None = None,
    model_path: NonEmptyStr | None = None, resource_roots: Annotated[list[NonEmptyStr], Field(min_length=1)] | None = None,
    textures: Bindings | None = None, uv_mode: UVMode | None = None,
    minecraft_version: str | None = None, front_facing: HorizontalFacing | None = None,
    views: ModelViews | None = None,
    custom_views: Annotated[list[CameraAngleSpec], Field(min_length=1, max_length=12)] | None = None,
    include_default_corners: bool = True, bare: bool = False,
    panel_size: Annotated[StrictInt, Field(ge=32, le=512)] | None = None,
    backgrounds: ReviewBackgrounds | None = None, uv_overlay: bool = False,
    uv_detail: UVDetail | None = None, save_preview_to: str = "",
) -> ToolOutput[ModelReviewResult]:
    """Preview a static Java block model with UV mappings, texel density, coplanar face checks and Alpha blending.

    Projects created by create_minecraft_model embed their geometry, UV mode, version, and front_facing, so you
    can review by filename alone. Replacing geometry retains unspecified project settings; JSON models use
    their own UVs. Texture dimensions come from slices or PNGs (no texture_size argument).
    Check diagnostics (warnings first), including coplanar overlaps.

    Args:
        filename: Native .aseprite/.ase (defaults to active unless model_path or per-slot png_path reads PNGs directly) or a static PNG.
        preset: Override with a preset (cube/slab/stairs/pane/framed_glass). Omit shape args to reuse an embedded project spec or default cube.
        elements: Custom boxes in -16..32 units, e.g. [{"to":[16,8,16]}]. Defaults to all faces and texture all.
        model_path: Existing static Java block model .json to load with parent and #texture resolution (read-only).
        resource_roots: Optional local resource root directories (containing assets/) searched in order for parents and PNGs.
        textures: Optional slot settings (slice_name, group, or standalone png_path). Untouched slots on model_path fall back to pack PNGs.
        uv_mode: Project by block position (default auto_relative), fit local size from UV zero, or stretch. Inherits embedded project spec when omitted.
        minecraft_version: Java release (default 1.21.1, or embedded spec). Multi-axis rotation needs 1.21.11+, force_translucent 26.1+.
        front_facing: Model front direction ('north', 'south', 'east', 'west'; default 'north', or embedded spec). Anchors front/front_*_3q cameras.
        views: Camera views: orthographic faces, 3D corners (*_above/*_below), or gentle front views ('front', 'front_left_3q', 'front_right_3q').
        custom_views: Optional custom orthographic camera angles [{azimuth, elevation, label?}] for unobstructed inspection of deep interiors.
        include_default_corners: Prepend the default SE/above and NW/below corners before views (default True). Set False with views or custom_views.
        bare: Render 3D view pages without chrome titles, headers, or legend bars so single-view previews can be composed directly (default False).
        panel_size: Target square pixel edge per 3D view panel, 32-512 (default 288, bounded by preview limits).
        backgrounds: Row backgrounds, e.g. checker (default), dark, light, transparent or hex.
        uv_overlay: Append a 2D per-slot UV wireframe overlay page showing face regions and orientation.
        uv_detail: 'full' includes per-face UV entries; 'summary' omits faces. Defaults to 'full' when uv_overlay=true, otherwise 'summary'.
        save_preview_to: Optional persistent PNG. Extra pages use -pageN and -uv suffixes.
    """
    request = ModelRequest(
        preset=preset, elements=elements, model_path=model_path, resource_roots=resource_roots,
        uv_mode=uv_mode, minecraft_version=minecraft_version, front_facing=front_facing,
    )
    parsed = parse_backgrounds(backgrounds or ["checker"])
    target = (
        preview_png_path(prepare_filename(save_preview_to, must_exist=False, anchor=False))
        if save_preview_to else None
    )

    async def prepare(locks: Reservation):
        first_page = _reserve_first_page(locks, target)
        resolved = await resolve_model_input(locks, filename, request, textures)
        if first_page is not None:
            check_paths(resolved.inputs, [first_page])
        return resolved, first_page

    async with resource_locks.prepare(prepare) as (resolved, first_page):
        source = await load_model(resolved)
    inputs = list(source.inputs)
    if first_page is not None:
        check_paths(inputs, [first_page])
    # Keep publication in the cancellable request, not in the CPU-bound renderer.
    pages = await to_thread(
        render_model_pages,
        resolved.plan,
        source,
        views or [],
        parsed,
        custom_views=custom_views or (),
        include_default_corners=include_default_corners,
        bare=bare,
        panel_size=panel_size,
        uv_overlay=uv_overlay,
    )
    destinations: list[Path | None] = []
    kind_counts: dict[str, int] = {}
    kind_totals = {kind: sum(1 for page in pages if page.kind == kind) for kind in ("views", "uv_overlay")}
    for page in pages:
        number = kind_counts.get(page.kind, 0) + 1
        kind_counts[page.kind] = number
        if target is None:
            destinations.append(None)
            continue
        suffix = ""
        if page.kind == "uv_overlay":
            suffix = "-uv" if kind_totals["uv_overlay"] == 1 else f"-uv-page{number}"
        elif number > 1:
            suffix = f"-page{number}"
        destinations.append(target.with_name(f"{target.stem}{suffix}{target.suffix}") if suffix else target)

    saved, pngs = await _publish_sheets([page.image for page in pages], destinations, inputs, first_page)
    previews = [
        ModelPreviewArtifact(
            **artifact.model_dump(), kind=page.kind, views=page.views, cell_size=page.cell_size, panels=page.panels,
        )
        for page, artifact in zip(pages, saved, strict=True)
    ]
    effective_uv_detail: UVDetail = uv_detail if uv_detail is not None else ("full" if uv_overlay else "summary")
    report = source.report.model_copy(
        update={"uv_mappings": format_uv_mappings(source.report.uv_mappings, effective_uv_detail)},
    )
    receipt = ModelReviewResult(
        **report.model_dump(), backgrounds=[bg.label for bg in parsed], previews=previews,
    )
    rendered_views = [view for page in pages if page.kind == "views" for view in page.views]
    selection = ", ".join([*rendered_views, *(["uv_overlay"] if uv_overlay else [])])
    summary = f"{receipt.settings()}, views={selection}, backgrounds={','.join(receipt.backgrounds)}"
    return ToolOutput(
        summary=summary,
        data=receipt,
        next=safe_next(
            _model_review_next,
            receipt,
            replay_args=resolved.replay_arguments(),
            textures=textures,
            views=views,
            custom_views=custom_views,
            uv_overlay=uv_overlay,
            uv_detail=uv_detail,
            include_default_corners=include_default_corners,
            bare=bare,
            panel_size=panel_size,
        ),
        pngs=pngs,
    )


async def review_minecraft_block(
    *, filename: str = "", template: BlockTemplate | None = None,
    minecraft_version: str = DEFAULT_MINECRAFT_VERSION,
    views: BlockViews | None = None, wall_modes: WallModes | None = None,
    shading: Literal["minecraft", "flat"] = "minecraft", backgrounds: ReviewBackgrounds | None = None,
    seam_preview: bool = False, label_font: str | None = None, label_scale: LabelScale = 1.0,
    save_preview_to: str = "",
) -> ToolOutput[BlockReviewResult]:
    """Review a Java full cube as a texture net and two opposite orthographic views.

    Args:
        filename: Native block project or a single square PNG for cube_all. Defaults to active.
        template: Optional explicit template. Otherwise infer from fixed slices and groups.
        minecraft_version: Verified Java Edition version.
        views: Extra orthographic face views in display order.
        wall_modes: tile for seamless repeat, array for a solid wall, mixed for a simulated front surrounded by sides.
        shading: Minecraft face lighting or flat colors.
        backgrounds: One set of views per background. Use dark (default), light, checker, transparent or a hex color.
        seam_preview: Add paired edge strips and a difference band.
        label_font: Optional local TrueType/OpenType font name or file.
        label_scale: Review label multiplier.
        save_preview_to: Optional persistent overview PNG. Extra pages use purpose and page suffixes.
    """
    parsed = parse_backgrounds(backgrounds or ["dark"])
    text = SheetText.load(label_font, label_scale)
    version = resolve_minecraft_version(minecraft_version, feature="block")
    target = (
        preview_png_path(prepare_filename(save_preview_to, must_exist=False, anchor=False))
        if save_preview_to else None
    )

    async def prepare(locks: Reservation):
        source = locks.source(filename, anchor=not is_png_path(filename))
        return source, _reserve_first_page(locks, target)

    async with resource_locks.prepare(prepare) as (source, first_page):
        project, png = _review_texture(source)
        inputs = [project]
        if first_page is not None:
            check_paths(inputs, [first_page])
        block = await load_block(project, template, png=png)
    walls = wall_modes or []
    selected = views or []
    if "mixed" in walls and not {"front", "side"} <= block.images.keys():
        raise ToolError("mixed requires an orientable template with front and side")
    tiled, seams = compare_seams(block)
    for slot, report in tiled.items():
        if report.left_right.max_delta or report.top_bottom.max_delta:
            block.diagnostics.append(TextureDiagnostic(
                level="info", code="tile_seam", slot=slot, message="See tile_seams for paired coordinates",
            ))
    for pair in seams:
        if pair.difference.max_delta:
            block.diagnostics.append(TextureDiagnostic(
                level="info", code="edge_seam", slot=pair.first_slot, message=", ".join(pair.edges),
            ))
    pages = []
    destinations = []
    for index, bg in enumerate(parsed, start=1):
        group = render_block_pages(
            block, version.version, text, selected, walls, shading == "minecraft", bg,
            seams if seam_preview and index == 1 else None,
        )
        counts = {}
        for page in group:
            number = counts.get(page.kind, 0) + 1
            counts[page.kind] = number
            pages.append((page, number, "checker" if page.kind == "seams" else bg.label))
            destination = target
            if target:
                suffix = f"-bg{index}" if index > 1 else ""
                if page.kind != "overview":
                    suffix += f"-{page.kind}"
                if sum(p.kind == page.kind for p in group) > 1:
                    suffix += f"-page{number}"
                destination = target.with_name(f"{target.stem}{suffix}{target.suffix}")
            destinations.append(destination)

    saved, pngs = await _publish_sheets([p.image for p, _, _ in pages], destinations, inputs, first_page)
    previews = [
        BlockPreviewArtifact(**artifact.model_dump(), kind=page.kind, page=number, slots=page.slots,
                             views=page.views, scale=page.scale, background=background)
        for (page, number, background), artifact in zip(pages, saved, strict=True)
    ]
    missing = text.missing
    receipt = BlockReviewResult(
        label_warning=f"Missing glyphs {missing!r}. Supply label_font." if missing else None,
        filename=source, source_kind=block.source_kind, template=block.template, face_size=block.size,
        minecraft_version=version.version, resource_pack_format=version.resource_pack_format, slots=block.slots,
        faces=block.rule.faces, previews=previews, tile_seams=tiled, edge_seams=seams, diagnostics=block.diagnostics,
    )
    warnings = sum(d.level == "warning" for d in block.diagnostics)
    summary = f"{block.template} template preview, {len(pages)} page(s), {warnings} warning(s)"
    if receipt.label_warning:
        summary += " " + receipt.label_warning
    return ToolOutput(summary=summary, data=receipt, next=safe_next(_block_review_next, receipt), pngs=pngs)


async def review_frame(
    *,
    filename: str = "",
    frame_index: FrameIndex,
    region: Region | None = None,
    palette: Palette | None = None,
    layer_name: LayerRef | None = None,
    layer_names: ReviewLayers | None = None,
    preview_mode: PreviewMode = "composite",
    backgrounds: ReviewBackgrounds | None = None,
    preview_scale: PreviewScale = "auto",
    thumbnail_sizes: list[ThumbnailSize] | None = None,
    diagnostic_views: DiagnosticViews | None = None,
    tile_preview: bool = False,
    show_grid: bool = False,
    grid_mode: GridMode = "full",
    save_preview_to: str = "",
    before: FrameReviewSnapshot | None = None,
    before_id: str | None = None,
    ctx: Context[Session] | None = None,
) -> ToolOutput[FrameReview]:
    """Render inline PNG previews and optional exact grids/diffs (read-only for PNG/BMP/WebP).

    For visuals use grid_mode="none"; for a patch select a layer and small region.

    Args:
        filename: Native project (defaults to active) or read-only PNG/BMP/WebP.
        frame_index: 1-based source frame.
        region: Canvas-coordinate rectangle; omit for the full canvas.
        palette: Character-to-hex mapping to stabilize grid characters.
        layer_name: Single RGB image layer (use path array if ambiguous).
        layer_names: RGB image layers read in request order.
        preview_mode: 'composite', 'layer' (raw selected cels), or 'both'.
        backgrounds: 1-6 backgrounds ('transparent', 'checker', presets dark/light/mc_hud/mc_slot/mc_slot_frame/mc_dark, or #RRGGBB).
        thumbnail_sizes: Optional shrunk rows ('native' or longest edge px).
        diagnostic_views: Optional 'silhouette' / 'grayscale' views.
        tile_preview: Append a 3x3 repeat on the first background.
        show_grid: Overlay pixel grid and 0-based rulers.
        grid_mode: 'full' (default; includes cel.edit), 'composite', or 'none' (minimal diff check).
        save_preview_to: Optional persistent PNG path.
        before: Inline baseline snapshot (composite or single layer_name).
        before_id: Session snapshot ID for the same file, frame, and region.
    """
    source = resolve_filename(filename)
    filename = prepare_filename(filename, anchor=not (source and is_raster_image(source)))
    options = FrameReviewOptions(
        frame_index=frame_index, region=region, palette=palette, layer_name=layer_name, layer_names=layer_names,
        preview_mode=preview_mode, backgrounds=backgrounds, preview_scale=preview_scale, thumbnail_sizes=thumbnail_sizes,
        diagnostic_views=diagnostic_views, tile_preview=tile_preview,
        show_grid=show_grid, grid_mode=grid_mode, save_preview_to=save_preview_to, before=before, before_id=before_id,
    )
    cache = ctx.request_context.lifespan_context.snapshots if ctx is not None else None
    rendered = await render_frame_review(prepare_frame_review(filename, options, cache))
    return ToolOutput(
        summary="Frame review",
        data=rendered.frame,
        next=safe_next(frame_review_steps, rendered.frame, options),
        pngs=rendered.images,
    )


def _unique_labels(raw_labels: list[str]) -> list[str]:
    counts: dict[str, int] = {}
    for label in raw_labels:
        counts[label] = counts.get(label, 0) + 1
    seen: dict[str, int] = {}
    result: list[str] = []
    for label in raw_labels:
        if counts[label] == 1:
            result.append(label)
        else:
            seen[label] = seen.get(label, 0) + 1
            result.append(f"{label}#{seen[label]}")
    return result


@dataclass(frozen=True, slots=True)
class _SheetTarget:
    source: str
    frame: int
    label: str
    slice_name: str | None = None


def _sheet_targets(
    filenames: list[str] | None, filename: str, frame_index: int,
    frame_indices: list[int] | None, slice_names: list[str] | None,
) -> list[_SheetTarget]:
    if filenames is not None:
        paths = [prepare_filename(path, anchor=False) for path in filenames]
        labels = _unique_labels([Path(path).stem for path in paths])
        return [
            _SheetTarget(path, 1 if is_raster_image(path) else frame_index, label)
            for path, label in zip(paths, labels, strict=True)
        ]

    source = prepare_filename(filename, anchor=False)
    if frame_indices is not None:
        if is_raster_image(source) and any(index != 1 for index in frame_indices):
            raise ToolError("External raster images only support frame_index=1")
        return [_SheetTarget(source, index, f"F{index}") for index in frame_indices]

    if is_raster_image(source) or is_gif(source):
        raise ToolError("slice_names requires a native .aseprite or .ase project")
    return [_SheetTarget(source, frame_index, name, name) for name in slice_names]


def _check_sheet_source(size: tuple[int, int], path: str) -> None:
    if size[0] * size[1] > MAX_REGION_PIXELS:
        raise ToolError(f"Contact sheet source exceeds the read budget. Use a smaller source: {path}")


def _sheet_input_conditions(targets: list[_SheetTarget], filenames: list[str] | None) -> list[FileCondition]:
    if filenames is not None:
        return [
            input_file(Path(target.source), f"filenames[{index}]")
            for index, target in enumerate(targets)
        ]
    return [input_file(Path(targets[0].source), "filename")]


async def _sheet_images(targets: list[_SheetTarget], staging: Path, files: ExitStack) -> list[Image.Image]:
    """Keep sources open for layout measurement. Batch all native samples in one process."""
    first = targets[0]
    if first.slice_name is not None:
        output = staging / "slice-frame.png"
        boxes = await run_operation(
            "render_contact_slices",
            {"frame_index": first.frame, "names": [target.slice_name for target in targets], "path": str(output)},
            list[tuple[int, int, int, int]], filename=first.source,
        )
        if len(boxes) != len(targets) or not output.is_file():
            raise ToolError("Aseprite returned incomplete slice previews")
        frame = files.enter_context(Image.open(output))
        _check_sheet_source(frame.size, first.source)
        for left, top, right, bottom in boxes:
            _check_sheet_source((right - left, bottom - top), first.source)
        return [frame.crop(box) for box in boxes]

    images: dict[int, Image.Image] = {}
    manifest = []
    outputs = {}
    for index, target in enumerate(targets):
        path = target.source
        if is_raster_image(path):
            image = files.enter_context(Image.open(path))
        elif is_gif(path):
            image = files.enter_context(open_gif(Path(path)))
            _check_sheet_source(image.size, path)
            try:
                image.seek(target.frame - 1)
            except EOFError as exc:
                raise ToolError(f"GIF frame {target.frame} is out of range: {path}") from exc
        else:
            output = staging / f"sheet-item-{index}.png"
            outputs[index] = output
            manifest.append({"source": path, "frame": target.frame, "path": str(output)})
            continue

        _check_sheet_source(image.size, path)
        images[index] = image

    if manifest:
        await run_operation("render_contact_frames", {"targets": manifest}, Literal[True])
        for index, output in outputs.items():
            if not output.is_file():
                raise ToolError("Aseprite exited successfully but wrote no contact-sheet frame")
            image = files.enter_context(Image.open(output))
            _check_sheet_source(image.size, targets[index].source)
            images[index] = image
    return [images[index] for index in range(len(targets))]


async def review_contact_sheet(
    *,
    filenames: Annotated[list[str], Field(min_length=1, max_length=12)] | None = None,
    filename: str = "",
    frame_index: FrameIndex = 1,
    frame_indices: Annotated[list[FrameIndex], Field(min_length=1, max_length=MAX_SHEET_ITEMS)] | None = None,
    slice_names: Annotated[list[str], Field(min_length=1, max_length=MAX_SHEET_ITEMS)] | None = None,
    labels: list[str] | None = None,
    label_font: str | None = None,
    scale: SheetScale | None = None,
    panel_size: Annotated[StrictInt, Field(ge=1)] | None = None,
    backgrounds: Annotated[list[str], Field(min_length=1, max_length=4)] | None = None,
    show_grid: bool = False,
    columns: Annotated[int, Field(ge=1, le=12)] | None = None,
    overflow_policy: SheetOverflowPolicy = "wrap",
    save_preview_to: str = "",
) -> ToolOutput[ContactSheetReview]:
    """Compare sprites, frames or slices in one labeled PNG (budget: 2560px max edge, 4,194,304 total px). Keeps the active project unchanged.

    Args:
        filenames: 1-12 native projects, GIFs or PNG/BMP/WebP references in display order.
        filename: Single project for frames or slices (defaults to active).
        frame_index: 1-based native/GIF frame for files or slices.
        frame_indices: 1-16 frames from one source.
        slice_names: 1-16 named slices from one project.
        labels: One title per item. Unsupported automatic titles use numbered keys.
        label_font: Font name, filename (e.g. msyh.ttc) or .ttf/.otf/.ttc path for missing glyphs.
        scale: Integer 1-16 (default 8), downscale float 0.1-0.99 (without show_grid), or 'auto'.
        panel_size: Square display area in pixels. Default overflow_policy='wrap' fits each item at integer 1-16x (requires panel_size >= longest source edge); pass overflow_policy='fit_scale' (without show_grid) to downscale oversized items into panel_size.
        backgrounds: 1-4 backgrounds, one aligned row per background in each group.
        show_grid: Overlay pixel grid and rulers (requires scale >= 1).
        columns: Target items per group across all backgrounds.
        overflow_policy: 'wrap' keeps >=1x and wraps columns (default); 'fit_scale' preserves columns and downscales below 1x (down to 0.1x without show_grid), including oversized panel_size items.
        save_preview_to: Persistent PNG path.
    """
    targets = _sheet_targets(filenames, filename, frame_index, frame_indices, slice_names)
    if labels is not None and len(labels) != len(targets):
        raise ToolError(f"labels count ({len(labels)}) must match item count ({len(targets)})")
    originals = labels if labels is not None else [target.label for target in targets]
    titles = measure_sheet_titles(originals, label_font, automatic=labels is None)
    parsed_bgs = parse_backgrounds(backgrounds)
    save_target = resolve_save_preview_path(save_preview_to)
    inputs = _sheet_input_conditions(targets, filenames) if save_target is not None else []
    if save_target is not None:
        check_paths(inputs, [save_target])

    with tempfile.TemporaryDirectory(prefix="aseprite-contact-") as staging_dir, ExitStack() as files:
        try:
            sprites = await _sheet_images(targets, Path(staging_dir), files)
            sizes = [image.size for image in sprites]
            layout = plan_contact_sheet(
                sizes, titles=titles, backgrounds=parsed_bgs, show_grid=show_grid,
                columns=columns, scale=scale, panel_size=panel_size, overflow_policy=overflow_policy,
            )
            sheet = layout.render(sprites)
        except (OSError, Image.DecompressionBombError) as exc:
            raise ToolError(f"Could not read contact sheet source: {exc}") from exc

    entries = [
        ContactSheetEntry(
            label=label, display_label=displayed, source=target.source, frame=target.frame, slice_name=target.slice_name,
            width=width, height=height, effective_scale=panel.scale, content_boxes=panel.content_boxes,
        )
        for target, label, displayed, (width, height), panel in zip(
            targets, originals, titles.labels, sizes, layout.panels, strict=True,
        )
    ]
    summary = f"Contact sheet rendered ({len(entries)} items)"
    if layout.columns < layout.requested_columns:
        summary += (
            f". Wrapped from {layout.requested_columns} to {layout.columns} columns "
            f"({layout.layout_adjustment_reason}); use overflow_policy='fit_scale' to keep rows aligned."
        )
    elif isinstance(layout.requested_scale, (int, float)) and layout.common_scale is not None and layout.common_scale < layout.requested_scale:
        req_text = f"{layout.requested_scale}x" if isinstance(layout.requested_scale, int) else f"{layout.requested_scale:g}x"
        eff_text = f"{layout.common_scale}x" if isinstance(layout.common_scale, int) else f"{layout.common_scale:g}x"
        summary += (
            f". Scaled from {req_text} to {eff_text} "
            f"to keep {layout.columns} columns ({layout.layout_adjustment_reason})."
        )
    elif layout.requested_scale == "auto" and isinstance(layout.common_scale, float) and layout.common_scale < 1:
        summary += (
            f". Downscaled to {layout.common_scale:g}x "
            f"to keep {layout.columns} columns ({layout.layout_adjustment_reason})."
        )
    if titles.numbered:
        summary += ". Missing title glyphs. Match entries[].display_label to label or pass label_font for the original titles."
    preview = Path(get_review_directory()) / f"contact-{uuid.uuid4().hex}.png"
    try:
        sheet.save(preview)
        if save_target is not None:
            publish_preview(preview, save_target, inputs=inputs)
        data = ContactSheetReview(
            entries=entries, backgrounds=[bg.label for bg in parsed_bgs],
            preview_png=str(preview), saved_preview_png=str(save_target.path) if save_target is not None else None,
            preview_scale=layout.common_scale,
            preview_width=sheet.width, preview_height=sheet.height, columns=layout.columns,
            requested_columns=layout.requested_columns,
            requested_scale=layout.requested_scale,
            layout_adjustment_reason=layout.layout_adjustment_reason,
        )
        return ToolOutput(
            summary=summary,
            data=data,
            next=safe_next(_contact_sheet_next, data),
            pngs=[preview.read_bytes()],
        )
    except BaseException:
        preview.unlink(missing_ok=True)
        raise
