local cels = require("lua_runtime.cels")
local layers = require("lua_runtime.layers")
local region_pixels = require("lua_runtime.pixels")
local project = require("lua_runtime.project")
local palette = {}
local pixels = app.pixelColor

function palette.changed(sprite, colors)
    local stored = sprite.palettes[1]
    if not stored or #stored ~= #colors then return true end
    for index, result in ipairs(colors) do
        local old = stored:getColor(index - 1)
        local red, green, blue, alpha = table.unpack(result)
        if old.red ~= red or old.green ~= green or old.blue ~= blue or old.alpha ~= alpha then return true end
    end
    return false
end

function palette.set(sprite, colors)
    local stored = Palette(#colors)
    for index, rgba in ipairs(colors) do
        local red, green, blue, alpha = table.unpack(rgba)
        stored:setColor(index - 1, Color{r = red, g = green, b = blue, a = alpha})
    end
    sprite:setPalette(stored)
end

function palette.set_palette(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    palette.set(sprite, args.colors)
    return project.save(sprite, output, {})
end

function palette.get_palette()
    local sprite = assert(app.activeSprite, "No active sprite")
    local stored = assert(sprite.palettes[1], "No palette")
    local colors = {}
    for index = 0, #stored - 1 do
        local color = stored:getColor(index)
        colors[#colors + 1] = string.format("#%02X%02X%02X", color.red, color.green, color.blue)
    end
    return colors
end

local function require_frame_range(sprite, first, last)
    if first < 1 or last > #sprite.frames or first > last then
        error("Frame range out of bounds (sprite has " .. #sprite.frames
            .. " frame(s), 1-based); call add_frames (step 2) first")
    end
end

local function rgb_key(red, green, blue)
    return red * 65536 + green * 256 + blue
end

local function color_lookup(mappings)
    local lookup = {}
    for _, mapping in ipairs(mappings) do
        local key = rgb_key(mapping[1], mapping[2], mapping[3])
        if lookup[key] == nil then
            lookup[key] = {mapping[4], mapping[5], mapping[6]}
        end
    end
    return lookup
end

local function remapped_value(value, lookup)
    local alpha = pixels.rgbaA(value)
    if alpha == 0 then return nil end
    local color = lookup[rgb_key(pixels.rgbaR(value), pixels.rgbaG(value), pixels.rgbaB(value))]
    if not color then return nil end
    local replacement = pixels.rgba(color[1], color[2], color[3], alpha)
    if replacement ~= value then return replacement end
    return nil
end

local function remap_cel(cel, lookup, region, unlink)
    local image = cel.image
    local x0, y0, x1, y1 = 0, 0, image.width - 1, image.height - 1
    if region then
        local position = cel.position
        x0, y0 = math.max(0, region.x - position.x), math.max(0, region.y - position.y)
        x1 = math.min(image.width, region.x + region.width - position.x) - 1
        y1 = math.min(image.height, region.y + region.height - position.y) - 1
    end
    local count = 0
    for y = y0, y1 do
        for x = x0, x1 do
            local replacement = remapped_value(image:getPixel(x, y), lookup)
            if replacement then
                if unlink and count == 0 and cels.is_linked(cel) then
                    local replacement = cels.replace_linked(cel, image, cel.position)
                    image = replacement.image
                end
                image:putPixel(x, y, replacement)
                count = count + 1
            end
        end
    end
    return count
end

function palette.remap_colors_in_cel_range(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    require_frame_range(sprite, args.start_frame, args.end_frame)
    local target = layers.require_leaf(sprite, args.layer_name, false)

    local source_index = args.source_frame_index or args.start_frame
    if source_index < 1 or source_index > #sprite.frames then error("Source frame out of range") end
    local source = sprite.frames[source_index]
    local lookup = color_lookup(args.mappings)
    app.transaction(function()
        for index = args.start_frame, args.end_frame do
            local frame = sprite.frames[index]
            local cel = target:cel(frame)
            if not cel and args.create_missing_cels then
                local original = target:cel(source)
                if original then
                    cel = sprite:newCel(target, frame, original.image:clone(), original.position)
                else
                    cel = cels.require_cel(sprite, target, frame, true)
                end
            end
            if cel then remap_cel(cel, lookup, nil, false) end
        end
    end)
    return project.save(sprite, output, {layers.path(target)})
end

function palette.recolor_by_luminance(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local target = region_pixels.require_rgb_layer(sprite, args.layer_name)
    local last = args.end_frame or #sprite.frames
    require_frame_range(sprite, args.start_frame, last)
    local lookup = color_lookup(args.mappings)
    local count = 0
    app.transaction(function()
        for index = args.start_frame, last do
            local cel = target:cel(sprite.frames[index])
            if cel then count = count + remap_cel(cel, lookup, args.region, true) end
        end
    end)
    local paths = {layers.path(target)}
    if count == 0 then return {changed = false, layer_paths = paths, data = 0} end
    return project.save(sprite, output, paths, count)
end

local function quantize_image(image, nearest)
    local count = 0
    for y = 0, image.height - 1 do
        for x = 0, image.width - 1 do
            local value = image:getPixel(x, y)
            local alpha = pixels.rgbaA(value)
            if alpha > 0 then
                local r, g, b = pixels.rgbaR(value), pixels.rgbaG(value), pixels.rgbaB(value)
                local color = nearest(r, g, b)
                if color[1] ~= r or color[2] ~= g or color[3] ~= b then
                    image:putPixel(x, y, pixels.rgba(color[1], color[2], color[3], alpha))
                    count = count + 1
                end
            end
        end
    end
    return count
end

function palette.quantize_to_palette(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local stored = assert(sprite.palettes[1], "No palette")
    if #stored == 0 then error("No palette") end
    local last = args.end_frame or #sprite.frames
    require_frame_range(sprite, args.start_frame, last)

    local targets, paths = {}, {}
    if args.layer_name then
        local target = layers.require_leaf(sprite, args.layer_name, false)
        targets[1] = target
        paths[1] = layers.path(target)
    else
        for _, layer in ipairs(sprite.layers) do
            if layer.isImage then targets[#targets + 1] = layer end
        end
    end

    local colors = {}
    for index = 0, #stored - 1 do
        local color = stored:getColor(index)
        colors[#colors + 1] = {color.red, color.green, color.blue}
    end
    local cache = {}
    local function nearest(r, g, b)
        local key = rgb_key(r, g, b)
        if cache[key] then return cache[key] end
        local best, distance = colors[1], math.huge
        for _, color in ipairs(colors) do
            local dr, dg, db = r - color[1], g - color[2], b - color[3]
            local red_sum = r + color[1]
            local squared = (1024 + red_sum) * dr * dr + 2048 * dg * dg + (1534 - red_sum) * db * db
            if squared < distance then best, distance = color, squared end
        end
        cache[key] = best
        return best
    end

    local count = 0
    app.transaction(function()
        for _, layer in ipairs(targets) do
            for index = args.start_frame, last do
                local cel = layer:cel(sprite.frames[index])
                if cel then count = count + quantize_image(cel.image, nearest) end
            end
        end
    end)
    return project.save(sprite, output, paths, count)
end

function palette.set_color_mode(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    app.command.ChangePixelFormat{format = args.mode}
    return project.save(sprite, output, {})
end

return palette
