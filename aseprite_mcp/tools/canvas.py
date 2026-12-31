import json
from pathlib import Path
import tempfile
from typing import Annotated

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ..core.colors import hex_rgba
from ..core.concurrency import Reservation, resource_locks
from ..core.contracts import (
    ContractModel, LayerGroupSpec, LayerPath, LayerRef, NextStep, NonEmptyStr, Point, PositiveInt, Region,
    StoredPaletteColors, ToolOutput,
)
from ..core.editing import (
    NATIVE_EXTENSIONS, compile_canvas_layers, edit_output, execute_edit_operation, execute_edit_with_data,
    new_project_path, parse_palette_colors,
)
from ..core.file_publication import check_paths, existing_target, observe_target
from ..core.minecraft.block import BlockTemplate, TEMPLATES
from ..core.minecraft.custom_block import Elements, ModelPreset, SlotUvSummary, UVDetail, format_uv_mappings
from ..core.minecraft.geometry import HorizontalFacing, UVMode
from ..core.minecraft.model_project import (
    build_model_canvas_request, build_model_update_request, plan_model_project, plan_model_project_update,
    resolve_model_project_update, staged_model_canvas_dir,
)
from ..core.minecraft.model_spec import ModelRequest
from ..core.minecraft.version import DEFAULT_MINECRAFT_VERSION
from ..core.raster_import import prepare_import_image
from ..core.results import CreateCanvasReceipt, EditReceipt
from ..core.state import anchor_created_project, prepare_filename
from ..core.static_textures import TextureDiagnostic
from ..core.workflow import next_step, safe_next


def _color_planes(palette: list[str] | None, width: int, height: int) -> tuple[list[str], dict[str, str]]:
    colors = [color for color in palette or () if hex_rgba(color)[3]] or ["#99E5CF", "#439BA3"]
    planes = ["AAAB", "AABB", "ABB."] if len(colors) > 1 else ["AAAA", "AAAA", "AAA."]
    return [row[:width] for row in planes[:height]], dict(zip("AB", colors))


def _slot_draw_step(filename: str, slots: dict[str, Region], palette: list[str] | None) -> NextStep:
    slot, region = next(iter(slots.items()))
    rows, colors = _color_planes(palette, region.width, region.height)
    example = {
        "filename": filename, "palette": colors,
        "maps": [{"layer_name": [slot, "base"], "frame_index": 1, "slice_name": slot, "rows": rows}],
    }
    return next_step(
        "draw_sprite_maps", args={"filename": filename}, missing=("maps",),
        when=(
            "Template only. Supply your own rows and palette in slice-local coordinates. "
            "Before patching existing pixels, review the layer using the slot’s canvas region.\n"
            + json.dumps(example, ensure_ascii=False)
        ),
    )


def _minecraft_model_next(
    filename: str, slots: dict[str, Region], palette: list[str] | None = None,
) -> list[NextStep]:
    return [
        _slot_draw_step(filename, slots, palette),
        next_step(
            "review_minecraft_model",
            when="check the blockout, then inspect mapped textures against the UV overlay",
            args={"filename": filename, "uv_overlay": True},
        ),
    ]


def _minecraft_block_next(
    filename: str, template: BlockTemplate, slots: dict[str, Region], palette: list[str] | None,
) -> list[NextStep]:
    return [
        _slot_draw_step(filename, slots, palette),
        next_step(
            "review_minecraft_block",
            when="compare the texture net and both cube corners",
            args={"filename": filename, "template": template},
        ),
    ]


def _create_canvas_next(
    filename: str, first_image_layer: LayerPath | None, palette: list[str] | None, width: int, height: int,
) -> list[NextStep]:
    if first_image_layer is None:
        draw = next_step("add_layer", when="name a drawable layer in the new project",
                         args={"filename": filename}, missing=("layer_name",))
    else:
        rows, colors = _color_planes(palette, width, height)
        args = {
            "filename": filename, "frame_index": 1,
            "review": {"frame_index": 1, "thumbnail_sizes": ["native"], "grid_mode": "none"},
        }
        example = {
            **args, "palette": colors, "maps": [{"layer_name": first_image_layer, "rows": rows}],
        }
        draw = next_step(
            "draw_sprite_maps", args=args, missing=("maps",),
            when=(
                "Template only. Supply your own rows and character palette for the silhouette and large color planes. "
                "Keep covered pixels on separate layers. Check angle and contrast at 1× before detailing. "
                'Set review.backgrounds for the scene (items: ["mc_slot_frame", "mc_hud"]).\n'
                + json.dumps(example, ensure_ascii=False)
            ),
        )
    return [
        draw,
        next_step(
            "add_frames",
            when="choose how many frames to add for animation",
            args={"filename": filename},
            missing=("count",),
        ),
    ]


def _add_layer_next(filename: str, layer_paths: list[LayerPath]) -> list[NextStep]:
    layer = json.dumps(layer_paths[0], ensure_ascii=False)
    return [next_step(
        "draw_sprite_maps",
        when=f"supply rows and a character palette for the new layer_name={layer}; "
             "match the edit and review frames and check the composite at 1× on the target backgrounds",
        args={"filename": filename, "frame_index": 1,
              "review": {"frame_index": 1, "thumbnail_sizes": ["native"], "grid_mode": "none"}},
        missing=("maps",),
    )]


def _add_group_next(filename: str, layer_paths: list[LayerPath]) -> list[NextStep]:
    return [next_step(
        "add_layer",
        when="name a new image layer in this group",
        args={"filename": filename, "group": layer_paths[0]},
        missing=("layer_name",),
    )]


class _CanvasCreation(ContractModel):
    palette_size: int
    first_image_layer: LayerPath | None = None


class AtlasSlice(ContractModel):
    name: str = Field(min_length=1)
    center: Region | None = Field(default=None, description="Optional nine-slice center in slice-local pixels.")


class AtlasRegion(ContractModel):
    source: Region
    layer_path: LayerPath
    destination: Point | None = Field(default=None, description="Destination origin. Defaults to the source origin.")
    slice: AtlasSlice | None = None


async def create_atlas_project(
        *,
        filename: NonEmptyStr,
        image_path: NonEmptyStr,
        regions: Annotated[list[AtlasRegion], Field(min_length=1)],
        overwrite: bool = False,
) -> ToolOutput[EditReceipt]:
    """Create and anchor a layered single-frame project from selected regions of a PNG.

    Args:
        filename: New native project path.
        image_path: Single-frame source PNG. Its dimensions define the canvas.
        regions: Source rectangles and exact destination layer paths, ordered bottom to top on first occurrence.
        overwrite: Replace an existing native project only after a successful import.
    """
    filename = new_project_path(filename)
    destination = observe_target(Path(filename), "filename", overwrite=overwrite)
    image_path = prepare_filename(image_path, anchor=False)
    if Path(image_path).suffix.lower() != ".png":
        raise ToolError("Atlas source must be a PNG")

    for index, region in enumerate(regions, start=1):
        if any(not segment.strip() for segment in region.layer_path):
            raise ToolError(f"Region {index} must use non-blank layer path segments")
        if region.slice is not None and not region.slice.name.strip():
            raise ToolError(f"Region {index} must use a non-blank slice name")

    prepared = prepare_import_image(image_path, allowed_formats=("PNG",))
    check_paths([prepared.input_file], [destination])
    with tempfile.TemporaryDirectory(prefix="aseprite-atlas-import-") as staging:
        staged_png = Path(staging) / "atlas.png"
        try:
            prepared.image.save(staged_png)
        except OSError as exc:
            raise ToolError(f"Could not stage the decoded atlas PNG: {exc}") from exc
        execution = await execute_edit_operation(
            "create_atlas_project",
            {"image_path": str(staged_png), "regions": [region.model_dump(exclude_none=True) for region in regions]},
            destination=destination, inputs=[prepared.input_file],
        )
    notice = anchor_created_project(filename)
    return edit_output(f"Atlas project created: {filename} ({notice}).", filename, execution, frame=1)


class BlockCanvas(CreateCanvasReceipt):
    template: BlockTemplate
    face_size: int
    width: int
    height: int
    slots: dict[str, Region]


class ModelCanvas(CreateCanvasReceipt):
    preset: ModelPreset | None = None
    model_path: str | None = None
    parent_chain: list[str] = []
    minecraft_version: str
    uv_mode: UVMode
    front_facing: HorizontalFacing = "north"
    width: int
    height: int
    slots: dict[str, Region]
    slot_aliases: dict[str, str]
    texture_references: dict[str, str]
    uv_mappings: dict[str, SlotUvSummary]
    diagnostics: list[TextureDiagnostic]
    imported_slots: dict[str, str]
    uv_guide_layer: str | None = None


class ModelCanvasUpdate(ModelCanvas):
    preserved_slots: list[str]
    added_slots: list[str]
    unused_slots: list[str]
    removed_slots: list[str]


async def create_minecraft_model(
        *,
        filename: NonEmptyStr,
        preset: ModelPreset | None = None,
        elements: Elements | None = None,
        model_path: NonEmptyStr | None = None,
        resource_roots: Annotated[list[NonEmptyStr], Field(min_length=1)] | None = None,
        uv_mode: UVMode = "auto_relative",
        minecraft_version: str = DEFAULT_MINECRAFT_VERSION,
        front_facing: HorizontalFacing = "north",
        texture_size: PositiveInt = 16,
        import_existing_textures: bool = True,
        include_uv_guide: bool = True,
        uv_detail: UVDetail = "full",
        palette: StoredPaletteColors | None = None,
        overwrite: bool = False,
) -> ToolOutput[ModelCanvas]:
    """Create a one-frame RGB project with an embedded model spec and hidden UV guide.

    Each sprite gets a named slice and layers for base, shade, highlight and accents. The model geometry,
    UV mode, version, and front_facing are embedded in the .aseprite project so review_minecraft_model and
    export_minecraft_model reuse them automatically. To revise geometry without erasing painted textures,
    use update_minecraft_model instead of overwrite=true.

    Args:
        filename: New .aseprite or .ase project path (absolute, or relative when ASEPRITE_MCP_WORKSPACE is configured).
        preset: Default cube. Slab, stairs and pane use slot all. framed_glass creates frame and glass slots.
        elements: Custom boxes in -16..32 units, e.g. [{"to":[16,8,16],"texture":"base"}].
        model_path: Existing static Java block model .json whose slots and UVs define the project layout.
        resource_roots: Optional local resource root directories (containing assets/) searched for parent models and existing PNGs.
        uv_mode: auto_relative aligns rotated pieces across the block. auto_size starts at zero. stretch uses the full sprite.
        minecraft_version: Verified Java Edition release (default '1.21.1').
        front_facing: Horizontal side authored as the model front ('north', 'south', 'east', 'west'; default 'north').
        texture_size: Default square pixel size for newly created slots without an imported PNG (default 16). Review and export always read actual slice/PNG sizes.
        import_existing_textures: When model_path resolves existing PNGs, import them into each slot's base layer (default True).
        include_uv_guide: Add a top-level hidden reference layer marking each face's pixel UV rectangle (default True).
        uv_detail: 'full' (default) returns per-face UV rectangles for painting; 'summary' omits per-face entries.
        palette: Optional ordered project palette colors.
        overwrite: Replace an existing native project from scratch (clears painted pixels; use update_minecraft_model to keep artwork).
    """
    target = new_project_path(filename)
    model = ModelRequest(
        preset=preset, elements=elements, model_path=model_path, resource_roots=resource_roots,
        uv_mode=uv_mode, minecraft_version=minecraft_version, front_facing=front_facing,
    )

    async def prepare(locks: Reservation):
        locks.reserve(writes=[Path(target)])
        destination = observe_target(Path(target), "filename", overwrite=overwrite)
        return destination, model.resolve(locks)

    async with resource_locks.prepare(prepare) as (destination, resolved):
        project_plan = plan_model_project(
            resolved,
            texture_size=texture_size,
            import_existing_textures=import_existing_textures,
            include_uv_guide=include_uv_guide,
        )
        with staged_model_canvas_dir() as staging:
            request = build_model_canvas_request(project_plan, Path(staging), palette=palette)
            execution, created = await execute_edit_with_data(
                "create_canvas", request, _CanvasCreation, destination=destination, inputs=project_plan.inputs,
            )

    plan = project_plan.model_plan
    receipt = ModelCanvas(
        filename=target,
        preset=plan.preset,
        model_path=str(plan.model_path) if plan.model_path is not None else None,
        parent_chain=list(plan.parent_chain),
        minecraft_version=plan.version.version,
        uv_mode=plan.uv_mode,
        front_facing=plan.front_facing,
        width=project_plan.width,
        height=project_plan.height,
        slots=project_plan.slots,
        slot_aliases=plan.slot_aliases,
        texture_references=plan.texture_references,
        uv_mappings=format_uv_mappings(project_plan.uv_mappings, uv_detail),
        diagnostics=project_plan.diagnostics,
        imported_slots=project_plan.imported_slots,
        uv_guide_layer=project_plan.uv_guide_layer,
        layer_paths=execution.layer_paths,
        palette_size=created.palette_size if palette else None,
        first_image_layer=created.first_image_layer,
    )
    notice = anchor_created_project(target)
    source_label = plan.model_path.name if plan.model_path is not None else (plan.preset or "custom")
    return ToolOutput(
        summary=f"Created Minecraft model project ({source_label}) at {target} ({notice})",
        data=receipt,
        next=safe_next(_minecraft_model_next, target, receipt.slots, palette),
    )


async def update_minecraft_model(
        *,
        filename: str = "",
        preset: ModelPreset | None = None,
        elements: Elements | None = None,
        model_path: NonEmptyStr | None = None,
        resource_roots: Annotated[list[NonEmptyStr], Field(min_length=1)] | None = None,
        uv_mode: UVMode | None = None,
        minecraft_version: str | None = None,
        front_facing: HorizontalFacing | None = None,
        texture_size: PositiveInt | None = None,
        import_existing_textures: bool = True,
        include_uv_guide: bool | None = None,
        remove_unused_slots: bool = False,
        uv_detail: UVDetail = "full",
) -> ToolOutput[ModelCanvasUpdate]:
    """Update a Minecraft model project's geometry, UVs, front_facing, and hidden UV guide while preserving painted slots.

    Existing slot slices and their layers/pixels remain untouched at their original coordinates. New slots are
    appended to the right of the canvas using imported PNG sizes or texture_size. Unused slices are preserved by
    default unless remove_unused_slots=true.

    Args:
        filename: Existing .aseprite or .ase model project (defaults to active).
        preset: Replace geometry with a preset. Omit preset, elements, and model_path to keep the embedded geometry.
        elements: Replace custom boxes in -16..32 units while keeping painted textures in matching slots.
        model_path: Replace geometry from an existing static Java block model .json.
        resource_roots: Optional local resource root directories (containing assets/) for model_path resolution.
        uv_mode: Optional UV mode override; inherits the embedded spec when omitted.
        minecraft_version: Optional Java Edition release override; inherits the embedded spec when omitted.
        front_facing: Optional horizontal front override ('north', 'south', 'east', 'west'); inherits embedded spec when omitted.
        texture_size: Default square pixel size for newly added slots without an imported PNG (never resizes existing slots).
        import_existing_textures: For model_path, import pack PNGs into newly added slots only (default True).
        include_uv_guide: Refresh or remove the hidden UV guide layer; inherits embedded setting when omitted.
        remove_unused_slots: Delete slices and top-level slot groups no longer referenced by the updated geometry (default False).
        uv_detail: 'full' (default) returns per-face UV rectangles; 'summary' omits per-face entries.
    """
    model = ModelRequest(
        preset=preset, elements=elements, model_path=model_path, resource_roots=resource_roots,
        uv_mode=uv_mode, minecraft_version=minecraft_version, front_facing=front_facing,
    )

    async def prepare(locks: Reservation):
        target = locks.source(filename, write=True)
        if Path(target).suffix.lower() not in NATIVE_EXTENSIONS:
            raise ToolError("update_minecraft_model requires a native .aseprite or .ase project")
        destination = existing_target(Path(target))
        state, resolved = await resolve_model_project_update(locks, target, model)
        return target, destination, state, resolved

    async with resource_locks.prepare(prepare) as (target, destination, state, resolved):
        update_plan = plan_model_project_update(
            state, resolved,
            texture_size=texture_size,
            import_existing_textures=import_existing_textures,
            include_uv_guide=include_uv_guide,
            remove_unused_slots=remove_unused_slots,
        )
        with staged_model_canvas_dir() as staging:
            request = build_model_update_request(update_plan, Path(staging))
            execution, updated = await execute_edit_with_data(
                "update_model_project", request, _CanvasCreation, filename=target,
                destination=destination, inputs=update_plan.inputs,
            )

    plan = update_plan.model_plan
    receipt = ModelCanvasUpdate(
        filename=target,
        preset=plan.preset,
        model_path=str(plan.model_path) if plan.model_path is not None else None,
        parent_chain=list(plan.parent_chain),
        minecraft_version=plan.version.version,
        uv_mode=plan.uv_mode,
        front_facing=plan.front_facing,
        width=update_plan.width,
        height=update_plan.height,
        slots=update_plan.slots,
        slot_aliases=plan.slot_aliases,
        texture_references=plan.texture_references,
        uv_mappings=format_uv_mappings(update_plan.uv_mappings, uv_detail),
        diagnostics=update_plan.diagnostics,
        imported_slots=update_plan.imported_slots,
        uv_guide_layer=update_plan.uv_guide_layer,
        preserved_slots=list(update_plan.preserved_slots),
        added_slots=list(update_plan.added_slots),
        unused_slots=list(update_plan.unused_slots),
        removed_slots=list(update_plan.removed_slots),
        layer_paths=execution.layer_paths,
        palette_size=updated.palette_size,
        first_image_layer=updated.first_image_layer,
    )
    summary = (
        f"Updated Minecraft model project at {target} "
        f"(preserved={len(receipt.preserved_slots)}, added={len(receipt.added_slots)}, "
        f"front={receipt.front_facing})"
    )
    return ToolOutput(
        summary=summary,
        data=receipt,
        next=safe_next(_minecraft_model_next, target, receipt.slots),
    )


async def create_minecraft_block(
        *, filename: NonEmptyStr, template: BlockTemplate, face_size: PositiveInt = 16,
        palette: StoredPaletteColors | None = None, overwrite: bool = False,
) -> ToolOutput[BlockCanvas]:
    """Create a one-frame RGB full cube with fixed square slices and matching layer groups.

    Args:
        filename: New .aseprite or .ase project.
        template: Java Edition parent template. cube uses a south-centered cross.
        face_size: Pixels per edge of one independent slot.
        palette: Optional ordered project colors.
        overwrite: Replace an existing project only after the new project is saved.
    """
    target = new_project_path(filename)
    destination = observe_target(Path(target), "filename", overwrite=overwrite)
    rule = TEMPLATES[template]
    slots = rule.layout(face_size)
    groups = [LayerGroupSpec(name=name, layers=["base", "shade", "highlight", "accents"]) for name in slots]
    width, height = rule.columns * face_size, rule.rows * face_size
    request = {
        "width": width, "height": height, **compile_canvas_layers(None, groups),
        "slots": {name: region.model_dump() for name, region in slots.items()},
        "palette": parse_palette_colors(palette) if palette else None,
    }
    execution, created = await execute_edit_with_data("create_canvas", request, _CanvasCreation, destination=destination)
    receipt = BlockCanvas(
        filename=target, template=template, width=width, height=height, face_size=face_size, slots=slots,
        layer_paths=execution.layer_paths, palette_size=created.palette_size if palette else None,
        first_image_layer=created.first_image_layer,
    )
    notice = anchor_created_project(target)
    return ToolOutput(
        summary=f"Created {template} at {target} ({notice})",
        data=receipt,
        next=safe_next(_minecraft_block_next, target, template, receipt.slots, palette),
    )


async def create_canvas(
        width: PositiveInt,
        height: PositiveInt,
        *,
        filename: NonEmptyStr,
        overwrite: bool = False,
        initial_layers: Annotated[list[NonEmptyStr], Field(min_length=1)] | None = None,
        layer_groups: Annotated[list[LayerGroupSpec], Field(min_length=1)] | None = None,
        palette: StoredPaletteColors | None = None,
) -> ToolOutput[CreateCanvasReceipt]:
    """Start a new .aseprite/.ase project with optional layers, groups and palette.

    Keep overlapping parts on separate layers. Block in the silhouette and color planes with
    `draw_sprite_maps` and inline `review` at 1×. For existing projects use `get_sprite_info`.

    Args:
        width: Width of the canvas in pixels
        height: Height of the canvas in pixels
        filename: Project path ending in .aseprite or .ase (absolute, or relative when ASEPRITE_MCP_WORKSPACE is configured).
            An omitted extension becomes .aseprite. The saved project becomes the active file.
        overwrite: Replace an existing native project (default False)
        initial_layers: Unique top-level layer names, listed bottom to top. Omit when using only layer_groups or Aseprite's default layer.
        layer_groups: Optional top-level layer groups with nested child layers or subgroups, listed bottom to top (e.g. [{"name": "helmet", "layers": ["base", "shade", "outline"]}]).
        palette: Optional ordered list of hex colors (#RGB, #RGBA, #RRGGBB or #RRGGBBAA) stored as the project palette.
    """
    filename = new_project_path(filename)
    destination = observe_target(Path(filename), "filename", overwrite=overwrite)
    colors = parse_palette_colors(palette) if palette is not None else None
    layer_tree = compile_canvas_layers(initial_layers, layer_groups)
    execution, creation = await execute_edit_with_data(
        "create_canvas", {"width": width, "height": height, **layer_tree, "palette": colors},
        _CanvasCreation, destination=destination,
    )

    notice = anchor_created_project(filename)
    receipt = CreateCanvasReceipt(
        filename=filename,
        layer_paths=execution.layer_paths,
        first_image_layer=creation.first_image_layer,
        palette_size=creation.palette_size if palette is not None else None,
    )
    return ToolOutput(
        summary=f"Canvas created: {filename} ({notice}).",
        data=receipt,
        next=safe_next(_create_canvas_next, filename, creation.first_image_layer, palette, width, height),
    )


async def add_layer(filename: str = "", *, layer_name: NonEmptyStr, group: LayerRef | None = None) -> ToolOutput[
    EditReceipt]:
    """Add a new layer to the Aseprite file.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        layer_name: Name of the new layer
        group: Optional group to place the new layer inside, by name or
            "group/subgroup" path (default: top level)
    """
    filename = prepare_filename(filename)

    execution = await execute_edit_operation("add_layer", {"layer_name": layer_name, "group": group}, filename)

    location = f" inside group '{group}'" if group else ""
    return edit_output(
        f"Layer '{layer_name}' added{location} to {filename}",
        filename,
        execution,
        None,
        next_steps=safe_next(_add_layer_next, filename, execution.layer_paths),
    )


async def add_group(filename: str = "", *, group_name: NonEmptyStr, parent_group: LayerRef | None = None) -> ToolOutput[
    EditReceipt]:
    """Add a new, empty group layer.

    Combine with add_layer(group=...) / duplicate_layer(group=...) to build a
    grouped layer structure.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        group_name: Name of the new group
        parent_group: Optional existing group to nest the new group inside, by
            name or "group/subgroup" path (default: top level)
    """
    filename = prepare_filename(filename)

    execution = await execute_edit_operation("add_group", {"group_name": group_name, "parent_group": parent_group},
                                             filename)

    location = f" inside '{parent_group}'" if parent_group else ""
    return edit_output(
        f"Group '{group_name}' created{location} in {filename}",
        filename,
        execution,
        None,
        next_steps=safe_next(_add_group_next, filename, execution.layer_paths),
    )
