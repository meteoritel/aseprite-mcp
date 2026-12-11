from mcp.server.mcpserver.exceptions import ToolError

from ..core.colors import parse_hex_color
from ..core.commands import parse_pixel_xy
from ..core.contracts import FrameIndex, LayerRef, Pixel, PositiveInt, TilePlacement, ToolOutput
from ..core.editing import edit_output, execute_edit_operation
from ..core.operations import run_operation
from ..core.results import EditReceipt, TileAt, TilemapInfo
from ..core.state import prepare_filename


async def create_tilemap_layer(filename: str = "", *, layer_name: str, tile_width: PositiveInt, tile_height: PositiveInt) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Create a tilemap layer with its own tileset.

    Sets the sprite grid to the tile size and adds a tilemap layer.
    Tile index 0 is always the empty tile; add real tiles with
    draw_on_tile (which creates tiles on demand).

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        layer_name: Name for the new tilemap layer
        tile_width: Tile width in pixels
        tile_height: Tile height in pixels
    """
    filename = prepare_filename(filename)
    if tile_width <= 0 or tile_height <= 0:
        raise ToolError("Tile dimensions must be > 0")

    execution = await execute_edit_operation(
        "create_tilemap_layer", {"layer_name": layer_name, "tile_width": tile_width, "tile_height": tile_height}, filename,
    )
    return (
        edit_output(f"Tilemap layer '{layer_name}' created with {tile_width}x{tile_height} "
        f"tiles in {filename}", filename, execution, None)
    )


async def draw_on_tile(filename: str = "", *, layer_name: LayerRef, tile_index: PositiveInt, pixels: list[Pixel]) -> ToolOutput[EditReceipt]:
    """[Step 2: Draw — requires Step 1 project] Draw pixels onto a tile in a tilemap layer's tileset.

    Coordinates are tile-local (0,0 = tile top-left). When tile_index
    equals the current tile count, a new tile is appended automatically.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        layer_name: Tilemap layer whose tileset to edit
        tile_index: Tile to draw on (1 = first real tile; 0 is reserved
            for the empty tile and cannot be drawn on)
        pixels: Tile-local x/y and RGB or RGBA hex colour for each pixel.
    """
    filename = prepare_filename(filename)
    if tile_index < 1:
        raise ToolError("tile_index must be >= 1 (tile 0 is the reserved empty tile)")
    if not pixels:
        raise ToolError("Pixels list cannot be empty")

    prepared_pixels = []
    for pixel in pixels:
        rgba = parse_hex_color(pixel.get("color", ""))
        if rgba is None:
            raise ToolError(f"Invalid color value: {pixel.get('color')}")
        r, g, b, a = rgba
        xy = parse_pixel_xy(pixel)
        if xy is None:
            raise ToolError(f"Invalid pixel coordinates: x={pixel.get('x')!r}, "
                f"y={pixel.get('y')!r} — must be integers")
        x, y = xy
        prepared_pixels.append({"x": x, "y": y, "rgba": (r, g, b, a)})

    execution = await execute_edit_operation(
        "draw_on_tile", {"layer_name": layer_name, "tile_index": tile_index, "pixels": prepared_pixels}, filename,
    )
    return (
        edit_output(f"Drew {len(pixels)} pixels on tile {tile_index} of '{layer_name}' "
        f"in {filename}", filename, execution, None)
    )


async def set_tiles(filename: str='', *, layer_name: LayerRef, frame_index: FrameIndex, tiles: list[TilePlacement]) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Place tiles on a tilemap layer by grid position.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        layer_name: Tilemap layer to edit
        frame_index: Frame index starting at 1
        tiles: List of {"col": int, "row": int, "tile_index": int}
            (col/row are grid coordinates; tile_index 0 clears the cell)
    """
    filename = prepare_filename(filename)
    if not tiles:
        raise ToolError("Tiles list cannot be empty")

    placements = [
        {"col": int(tile["col"]), "row": int(tile["row"]), "tile_index": int(tile["tile_index"])}
        for tile in tiles
    ]
    execution = await execute_edit_operation(
        "set_tiles", {"layer_name": layer_name, "frame_index": frame_index, "tiles": placements}, filename,
    )
    return (
        edit_output(f"Placed {len(tiles)} tiles on '{layer_name}' frame {frame_index} "
        f"in {filename}", filename, execution, frame_index)
    )


async def get_tile_at(filename: str='', *, layer_name: LayerRef, frame_index: FrameIndex, col: int, row: int) -> ToolOutput[TileAt]:
    """[Step 3: Inspect — requires Step 1 project] Read which tile is placed at a grid position.

    Args:
        filename: Aseprite file to read (optional; defaults to the
            session's active file)
        layer_name: Tilemap layer to read
        frame_index: Frame index starting at 1
        col: Grid column (0-based)
        row: Grid row (0-based)

    Returns:
        JSON with {col, row, tile_index} (0 = empty).
    """
    filename = prepare_filename(filename)

    result = await run_operation(
        "get_tile_at", {"layer_name": layer_name, "frame_index": frame_index, "col": col, "row": row},
        TileAt, filename=filename,
    )
    return ToolOutput(summary="Get tile at completed", data=result)


async def get_tilemap_info(filename: str = "", *, layer_name: LayerRef) -> ToolOutput[TilemapInfo]:
    """[Step 3: Inspect — requires Step 1 project] Get tilemap layer info: tile size, tile count, and map dimensions.

    Args:
        filename: Aseprite file to read (optional; defaults to the
            session's active file)
        layer_name: Tilemap layer to inspect

    Returns:
        JSON with tile_width, tile_height, tile_count (real tiles,
        excluding the empty tile 0), map_cols, map_rows.
    """
    filename = prepare_filename(filename)

    result = await run_operation("get_tilemap_info", {"layer_name": layer_name}, TilemapInfo, filename=filename)
    return ToolOutput(summary="Get tilemap info completed", data=result)
