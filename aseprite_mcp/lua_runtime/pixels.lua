local cels = require("lua_runtime.cels")
local layers = require("lua_runtime.layers")
local composite = require("lua_runtime.composite")
local pixels = {}
local rgba = app.pixelColor

local function at(image, x, y)
    if x >= 0 and y >= 0 and x < image.width and y < image.height then
        return image:getPixel(x, y)
    end
    return 0
end

function pixels.write_region(image, x_offset, y_offset, region, path)
    local file = assert(io.open(path, "wb"))
    local x_first = math.max(region.x, x_offset)
    local x_last = math.min(region.x + region.width, x_offset + image.width) - 1
    local blank = string.rep("\0", region.width * 4)
    local prefix = string.rep("\0", math.min(region.width, x_first - region.x) * 4)
    local suffix = string.rep("\0", math.min(region.width, region.x + region.width - 1 - x_last) * 4)
    for y = region.y, region.y + region.height - 1 do
        local source_y = y - y_offset
        if source_y < 0 or source_y >= image.height or x_first > x_last then
            assert(file:write(blank))
        else
            local row = {}
            for x = x_first, x_last do
                local pixel = image:getPixel(x - x_offset, source_y)
                row[#row + 1] = string.char(rgba.rgbaR(pixel), rgba.rgbaG(pixel), rgba.rgbaB(pixel), rgba.rgbaA(pixel))
            end
            assert(file:write(prefix, table.concat(row), suffix))
        end
    end
    assert(file:close())
end

function pixels.find_region_cel(sprite, ref, frame)
    if sprite.colorMode ~= ColorMode.RGB then
        error("Sprite maps require RGB mode; call set_color_mode(mode='rgb') (step 2) first.")
    end
    local layer = layers.require_leaf(sprite, ref, false)
    if layer.isTilemap then
        error("Layer '" .. layers.ref_text(ref) .. "' is a tilemap layer: its cel stores tile indexes, not pixels."
            .. " Tip: use get_composite_rect for the rendered colour.")
    end
    return layers.path(layer), layer:cel(frame)
end

local function read_original_cel(sprite, args)
    local frame = cels.require_frame(sprite, args.frame_index)
    local layer = layers.require_leaf(sprite, args.layer_name, false)
    if layer.isTilemap then
        error("Layer '" .. layers.ref_text(args.layer_name) .. "' is a tilemap layer: its cel stores tile indexes, not pixels."
            .. " Tip: use get_tile_at for the tile index at a grid cell, or get_composite_pixel / get_composite_rect for the rendered colour.")
    end
    return cels.require_cel(sprite, layer, frame, false)
end

local function channels(pixel)
    return {rgba.rgbaR(pixel), rgba.rgbaG(pixel), rgba.rgbaB(pixel), rgba.rgbaA(pixel)}
end

function pixels.get_pixel_color(args)
    local sprite = assert(app.activeSprite, "No active sprite")
    local cel = read_original_cel(sprite, args)
    return channels(at(cel.image, args.x - cel.position.x, args.y - cel.position.y))
end

function pixels.get_composite_pixel(args)
    local sprite = assert(app.activeSprite, "No active sprite")
    cels.require_frame(sprite, args.frame_index)
    return channels(at(composite.frame(sprite, args.frame_index), args.x, args.y))
end

function pixels.get_pixels_rect(args)
    local sprite = assert(app.activeSprite, "No active sprite")
    local cel = read_original_cel(sprite, args)
    pixels.write_region(cel.image, cel.position.x, cel.position.y, args.region, args.path)
    return true
end

function pixels.get_composite_rect(args)
    local sprite = assert(app.activeSprite, "No active sprite")
    cels.require_frame(sprite, args.frame_index)
    pixels.write_region(composite.frame(sprite, args.frame_index), 0, 0, args.region, args.path)
    return true
end

function pixels.get_sprite_map(args)
    local sprite = assert(app.activeSprite, "No active sprite")
    local frame = cels.require_frame(sprite, args.frame_index)
    if args.composite then
        pixels.write_region(composite.frame(sprite, args.frame_index), 0, 0, args.region, args.path)
        return {layer_path = {}}
    end
    local path, cel = pixels.find_region_cel(sprite, args.layer_name, frame)
    if not cel then
        error("No cel on layer " .. json.encode(path) .. " at frame " .. args.frame_index
            .. "; draw on this layer/frame with draw_sprite_maps (step 2) first.")
    end
    pixels.write_region(cel.image, cel.position.x, cel.position.y, args.region, args.path)
    return {layer_path = path}
end

return pixels
