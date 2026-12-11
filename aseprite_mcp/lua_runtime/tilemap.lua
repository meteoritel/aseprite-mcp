local cels = require("lua_runtime.cels")
local layers = require("lua_runtime.layers")
local project = require("lua_runtime.project")
local tilemap = {}

local function require_tilemap(sprite, ref)
    local layer = layers.find(sprite, ref)
    if not layer then
        error("Layer '" .. layers.ref_text(ref) .. "' not found. Existing layers: [" .. layers.names(sprite)
            .. "]; call create_tilemap_layer / add_layer (step 2) first or check get_sprite_info (step 3).")
    end
    if not layer.isTilemap then error("Layer is not a tilemap layer") end
    return layer
end

function tilemap.create_tilemap_layer(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    for _, layer in ipairs(sprite.layers) do
        if layer.name == args.layer_name then error("Layer with that name already exists") end
    end

    local layer
    app.transaction(function()
        sprite.gridBounds = Rectangle(0, 0, args.tile_width, args.tile_height)
        app.command.NewLayer {tilemap = true}
        layer = app.activeLayer
        layer.name = args.layer_name
    end)
    return project.save(sprite, output, {layers.path(layer)})
end

function tilemap.draw_on_tile(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local layer = require_tilemap(sprite, args.layer_name)
    local tileset = assert(layer.tileset, "Layer has no tileset")
    local index = args.tile_index
    if index > #tileset then
        error("tile_index out of range (tileset has " .. (#tileset - 1)
            .. " real tiles; pass " .. #tileset .. " to append)")
    end

    app.transaction(function()
        if index == #tileset then sprite:newTile(tileset) end
        local tile = tileset:tile(index)
        local image = tile.image:clone()
        for _, pixel in ipairs(args.pixels) do
            local x, y = pixel.x, pixel.y
            if x >= 0 and y >= 0 and x < image.width and y < image.height then
                image:putPixel(x, y, app.pixelColor.rgba(table.unpack(pixel.rgba)))
            end
        end
        tile.image = image
    end)
    return project.save(sprite, output, {})
end

function tilemap.set_tiles(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local frame = cels.require_frame(sprite, args.frame_index)
    local layer = require_tilemap(sprite, args.layer_name)
    local tileset, grid = layer.tileset, sprite.gridBounds
    local cols = math.ceil(sprite.width / grid.width)
    local rows = math.ceil(sprite.height / grid.height)
    for _, tile in ipairs(args.tiles) do
        if tile.col < 0 or tile.col >= cols or tile.row < 0 or tile.row >= rows then
            error("Tile position (" .. tile.col .. "," .. tile.row .. ") outside the " .. cols .. "x" .. rows .. " map")
        end
        if tile.tile_index < 0 or tile.tile_index >= #tileset then
            error("tile_index " .. tile.tile_index .. " out of range (tileset has " .. (#tileset - 1) .. " real tiles)")
        end
    end

    app.transaction(function()
        local cel = layer:cel(frame)
        local image
        if cel and cel.image.width == cols and cel.image.height == rows
            and cel.position.x == 0 and cel.position.y == 0 then
            image = cel.image
        else
            image = Image(cols, rows, ColorMode.TILEMAP)
            if cel then
                local old = cel.image
                local ox = cel.position.x // grid.width
                local oy = cel.position.y // grid.height
                for y = 0, old.height - 1 do
                    for x = 0, old.width - 1 do
                        local nx, ny = x + ox, y + oy
                        if nx >= 0 and ny >= 0 and nx < cols and ny < rows then
                            image:putPixel(nx, ny, old:getPixel(x, y))
                        end
                    end
                end
            end
            cel = sprite:newCel(layer, frame, image, Point(0, 0))
        end
        for _, tile in ipairs(args.tiles) do
            image:putPixel(tile.col, tile.row, tile.tile_index)
        end
        cel.image = image
    end)
    return project.save(sprite, output, {})
end

function tilemap.get_tile_at(args)
    local sprite = assert(app.activeSprite, "No active sprite")
    local frame = cels.require_frame(sprite, args.frame_index)
    local layer = require_tilemap(sprite, args.layer_name)
    local grid = sprite.gridBounds
    local cel = layer:cel(frame)
    local index = 0
    if cel then
        local x = args.col - cel.position.x // grid.width
        local y = args.row - cel.position.y // grid.height
        if x >= 0 and y >= 0 and x < cel.image.width and y < cel.image.height then
            index = app.pixelColor.tileI(cel.image:getPixel(x, y))
        end
    end
    return {col = args.col, row = args.row, tile_index = index}
end

function tilemap.get_tilemap_info(args)
    local sprite = assert(app.activeSprite, "No active sprite")
    local layer = require_tilemap(sprite, args.layer_name)
    local grid = sprite.gridBounds
    return {
        tile_width = grid.width, tile_height = grid.height, tile_count = #layer.tileset - 1,
        map_cols = math.ceil(sprite.width / grid.width), map_rows = math.ceil(sprite.height / grid.height),
    }
end

return tilemap
