import os
from pathlib import Path
import tempfile
from typing import Annotated

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ..core.contracts import (
    ContractModel, LayerGroupSpec, LayerPath, LayerRef, NonEmptyStr, Point, PositiveInt, Region,
    StoredPaletteColors, ToolOutput,
)
from ..core.editing import (
    compile_canvas_layers, edit_output, execute_edit_operation, execute_edit_with_data, new_project_path,
    parse_palette_colors,
)
from ..core.minecraft_block import BlockTemplate, TEMPLATES
from ..core.raster_import import prepare_import_image
from ..core.results import CreateCanvasReceipt, EditReceipt
from ..core.state import anchor_created_project, prepare_filename
from ..core.workflow import build_next_steps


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
    if os.path.exists(filename) and not overwrite:
        raise ToolError(f"Project already exists: {filename}; pass overwrite=true to replace it")
    image_path = prepare_filename(image_path, anchor=False)
    if Path(image_path).suffix.lower() != ".png":
        raise ToolError("Atlas source must be a PNG")
    if Path(filename).resolve() == Path(image_path).resolve():
        raise ToolError("Atlas source and new project must be distinct files")
    if not regions:
        raise ToolError("Specify at least one atlas region")

    for index, region in enumerate(regions, start=1):
        if any(not segment.strip() for segment in region.layer_path):
            raise ToolError(f"Region {index} must use non-blank layer path segments")
        if region.slice is not None and not region.slice.name.strip():
            raise ToolError(f"Region {index} must use a non-blank slice name")

    prepared = prepare_import_image(image_path, allowed_formats=("PNG",))
    with tempfile.TemporaryDirectory(prefix="aseprite-atlas-import-") as staging:
        staged_png = Path(staging) / "atlas.png"
        try:
            prepared.image.save(staged_png)
        except OSError as exc:
            raise ToolError(f"Could not stage the decoded atlas PNG: {exc}") from exc
        execution = await execute_edit_operation(
            "create_atlas_project",
            {"image_path": str(staged_png), "regions": [region.model_dump(exclude_none=True) for region in regions]},
            output_filename=filename,
        )
    notice = anchor_created_project(filename)
    return edit_output(f"Atlas project created: {filename} ({notice}).", filename, execution, frame=1)

class BlockCanvas(CreateCanvasReceipt):
    template: BlockTemplate
    face_size: int
    width: int
    height: int
    slots: dict[str, Region]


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
    if os.path.exists(target) and not overwrite:
        raise ToolError(f"Project already exists: {target}. Use overwrite=true to replace it")
    rule = TEMPLATES[template]
    slots = rule.layout(face_size)
    groups = [LayerGroupSpec(name=name, layers=["base", "shade", "highlight", "accents"]) for name in slots]
    width, height = rule.columns * face_size, rule.rows * face_size
    request = {
        "width": width, "height": height, **compile_canvas_layers(None, groups),
        "slots": {name: region.model_dump() for name, region in slots.items()},
        "palette": parse_palette_colors(palette) if palette else None,
    }
    execution, created = await execute_edit_with_data("create_canvas", request, _CanvasCreation, output_filename=target)
    receipt = BlockCanvas(
        filename=target, template=template, width=width, height=height, face_size=face_size, slots=slots,
        layer_paths=execution.layer_paths, palette_size=created.palette_size if palette else None,
    )
    notice = anchor_created_project(target)
    return ToolOutput(summary=f"Created {template} at {target} ({notice})", data=receipt)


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
    """Create and anchor a new .aseprite/.ase project (call BEFORE Step 2/3/4 tools).

    Pass `initial_layers`, `layer_groups`, and `palette` to build a multi-layer or grouped project
    with its stored palette in one invocation. To split a composite ASCII grid into editable
    layers in one step, use `call_tool("create_layered_sprite", ...)`.
    Next: Step 2 (`draw_sprite_maps`).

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
    if width <= 0 or height <= 0:
        raise ToolError("Width and height must be > 0")
    filename = new_project_path(filename)
    if os.path.exists(filename) and not overwrite:
        raise ToolError(f"Project already exists: {filename}; pass overwrite=true to replace it")
    if palette is not None and not palette:
        raise ToolError("palette must contain at least one color")
    colors = parse_palette_colors(palette) if palette is not None else None
    layer_tree = compile_canvas_layers(initial_layers, layer_groups)
    execution, creation = await execute_edit_with_data(
        "create_canvas", {"width": width, "height": height, **layer_tree, "palette": colors},
        _CanvasCreation, output_filename=filename,
    )

    notice = anchor_created_project(filename)
    receipt = CreateCanvasReceipt(
        filename=filename,
        layer_paths=execution.layer_paths,
        palette_size=creation.palette_size if palette is not None else None,
    )
    return ToolOutput(
        summary=f"Canvas created: {filename} ({notice}).",
        data=receipt,
        next=build_next_steps(
            "create_canvas", arguments={"palette": palette}, data=receipt, initialized_layer=creation.first_image_layer,
        ),
    )

async def add_layer(filename: str = "", *, layer_name: NonEmptyStr, group: LayerRef = "") -> ToolOutput[EditReceipt]:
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
    return edit_output(f"Layer '{layer_name}' added{location} to {filename}", filename, execution, None, tool_name="add_layer")

async def add_group(filename: str = "", *, group_name: NonEmptyStr, parent_group: LayerRef = "") -> ToolOutput[EditReceipt]:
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

    execution = await execute_edit_operation("add_group", {"group_name": group_name, "parent_group": parent_group}, filename)

    location = f" inside '{parent_group}'" if parent_group else ""
    return edit_output(f"Group '{group_name}' created{location} in {filename}", filename, execution, None, tool_name="add_group")
