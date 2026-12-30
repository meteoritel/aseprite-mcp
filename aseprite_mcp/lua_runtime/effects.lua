local cels = require("lua_runtime.cels")
local cel_edits = require("lua_runtime.cel_edit")
local layers = require("lua_runtime.layers")
local project = require("lua_runtime.project")
local hsl = require("lua_runtime.hsl")
local slices = require("lua_runtime.slices")
local effects = {}
local rgba = app.pixelColor

local bayer = {
    { 0,  8,  2, 10},
    {12,  4, 14,  6},
    { 3, 11,  1,  9},
    {15,  7, 13,  5},
}

local function edit_cel(args, output, transform)
    local sprite = assert(app.activeSprite, "No active sprite")
    local frame = cels.require_frame(sprite, args.frame_index)
    local target, data
    app.transaction(function()
        target = layers.require_leaf(sprite, args.layer_name, args.create_if_missing)
        local cel = cels.require_cel(sprite, target, frame, args.create_if_missing)
        data = transform(sprite, cel)
    end)
    return project.save(sprite, output, {layers.path(target)}, data)
end

function effects.outline_cel(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local batch = cel_edits.batch(sprite)
    local state = batch:state(args.layer_name, args.frame_index, false)
    local rect = args.slice_name and slices.require_bounded(sprite, args.slice_name).bounds
    local excluded = 0
    local red, green, blue = table.unpack(args.rgb)
    local outline = rgba.rgba(red, green, blue, 255)
    local notch = args.notch and rgba.rgba(table.unpack(args.notch))

    local function opaque(x, y)
        return cel_edits.in_canvas(sprite, x, y) and (not rect or slices.contains_pixel(rect, x, y))
            and rgba.rgbaA(state:original(x, y)) > 0
    end

    local left, top = 0, 0
    local right, bottom = sprite.width - 1, sprite.height - 1
    if rect then
        left, top = math.max(0, rect.x - 1), math.max(0, rect.y - 1)
        right = math.min(right, rect.x + rect.width)
        bottom = math.min(bottom, rect.y + rect.height)
    end
    for y = top, bottom do
        for x = left, right do
            if not opaque(x, y) then
                local neighbors = (opaque(x - 1, y) and 1 or 0) + (opaque(x + 1, y) and 1 or 0)
                    + (opaque(x, y - 1) and 1 or 0) + (opaque(x, y + 1) and 1 or 0)
                local adjacent = neighbors > 0 or (args.include_diagonals and (
                    opaque(x - 1, y - 1) or opaque(x + 1, y - 1) or opaque(x - 1, y + 1) or opaque(x + 1, y + 1)))
                if adjacent and rect and not slices.contains_pixel(rect, x, y) then
                    excluded = excluded + 1
                elseif adjacent then
                    state:put(x, y, neighbors == 3 and notch or outline)
                end
            end
        end
    end
    return batch:save(output, excluded)
end

function effects.drop_shadow(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    if sprite.colorMode ~= ColorMode.RGB then error("Drop shadow requires RGB mode") end
    local frame = cels.require_frame(sprite, args.frame_index)
    local source = layers.require_leaf(sprite, args.layer_name, false)
    if args.shadow_layer == "" then error("Specify a shadow_layer") end
    local shadow = layers.find(sprite, args.shadow_layer)
    local clip = args.clip_to_layer and layers.require_leaf(sprite, args.clip_to_layer, false)
    if source.isTilemap or (clip and clip.isTilemap) or (shadow and (shadow.isGroup or shadow.isTilemap or shadow.isBackground)) then
        error("Drop shadow requires image layers and a non-background output")
    end
    if shadow and (shadow == source or shadow == clip) then error("Shadow output must be a separate layer") end

    local cel = assert(source:cel(frame), "No source cel on this frame")
    local mask = clip and clip:cel(frame)
    local rect = args.slice_name and slices.require_bounded(sprite, args.slice_name).bounds
    local excluded = 0
    local source_x, source_y = cel.position.x + args.dx, cel.position.y + args.dy
    local left, top = math.max(0, source_x), math.max(0, source_y)
    local right = math.min(sprite.width, source_x + cel.image.width)
    local bottom = math.min(sprite.height, source_y + cel.image.height)
    if mask then
        left, top = math.max(left, mask.position.x), math.max(top, mask.position.y)
        right = math.min(right, mask.position.x + mask.image.width)
        bottom = math.min(bottom, mask.position.y + mask.image.height)
    end

    local image
    local written = false
    if (not clip or mask) and left < right and top < bottom then
        image = Image(right - left, bottom - top, ColorMode.RGB)
        local red, green, blue, opacity = table.unpack(args.tint)
        for y = top, bottom - 1 do
            for x = left, right - 1 do
                local coverage = rgba.rgbaA(cel.image:getPixel(x - source_x, y - source_y))
                local clipping = mask and rgba.rgbaA(mask.image:getPixel(x - mask.position.x, y - mask.position.y)) or 255
                local alpha = math.floor(coverage * clipping * opacity / 65025 + 0.5)
                if rect and not slices.contains_pixel(rect, x - args.dx, y - args.dy) then alpha = 0 end
                if alpha > 0 and rect and not slices.contains_pixel(rect, x, y) then
                    excluded = excluded + 1
                elseif alpha > 0 then
                    image:putPixel(x - left, y - top, rgba.rgba(red, green, blue, alpha))
                    written = true
                end
            end
        end
    end

    if rect and shadow then
        local batch = cel_edits.batch(sprite)
        local state = batch:state(args.shadow_layer, args.frame_index, true)
        state:clear(rect)
        if written then state:blend(image, left, top) end
        return batch:save(output, excluded)
    end

    app.transaction(function()
        if not shadow then
            shadow = layers.require_leaf(sprite, args.shadow_layer, true)
            if source.parent ~= sprite then shadow.parent = source.parent end
            shadow.stackIndex = source.stackIndex
        end
        local previous = shadow:cel(frame)
        if previous then sprite:deleteCel(previous) end
        if written then sprite:newCel(shadow, frame, image, Point(left, top)) end
    end)
    return project.save(sprite, output, {layers.path(shadow)}, excluded)
end

function effects.replace_color(args, output)
    local source_r, source_g, source_b = table.unpack(args.source)
    local dest_r, dest_g, dest_b = table.unpack(args.destination)
    return edit_cel(args, output, function(_, cel)
        local image = cel.image
        local count = 0
        for y = 0, image.height - 1 do
            for x = 0, image.width - 1 do
                local pixel = image:getPixel(x, y)
                local alpha = rgba.rgbaA(pixel)
                if alpha > 0 and math.abs(rgba.rgbaR(pixel) - source_r) <= args.tolerance
                    and math.abs(rgba.rgbaG(pixel) - source_g) <= args.tolerance
                    and math.abs(rgba.rgbaB(pixel) - source_b) <= args.tolerance then
                    image:putPixel(x, y, rgba.rgba(dest_r, dest_g, dest_b, alpha))
                    count = count + 1
                end
            end
        end
        return count
    end)
end

function effects.adjust_hsl(args, output)
    return edit_cel(args, output, function(_, cel)
        local image = cel.image
        for y = 0, image.height - 1 do
            for x = 0, image.width - 1 do
                local pixel = image:getPixel(x, y)
                local alpha = rgba.rgbaA(pixel)
                if alpha > 0 then
                    local hue, saturation, lightness = hsl.from_rgb(rgba.rgbaR(pixel), rgba.rgbaG(pixel), rgba.rgbaB(pixel))
                    hue = hue + args.hue_shift
                    saturation = math.min(1, math.max(0, saturation + args.saturation_shift / 100))
                    lightness = math.min(1, math.max(0, lightness + args.lightness_shift / 100))
                    local red, green, blue = hsl.to_rgb(hue, saturation, lightness)
                    image:putPixel(x, y, rgba.rgba(red, green, blue, alpha))
                end
            end
        end
    end)
end

local function dither_region(args, output, paint)
    local sprite = assert(app.activeSprite, "No active sprite")
    local batch = cel_edits.batch(sprite)
    local state = batch:state(args.layer_name, args.frame_index, args.create_if_missing)
    local left, top = math.max(0, args.x), math.max(0, args.y)
    local right = math.min(sprite.width, args.x + args.width)
    local bottom = math.min(sprite.height, args.y + args.height)
    for y = top, bottom - 1 do
        for x = left, right - 1 do
            local threshold = (bayer[(y % 4) + 1][(x % 4) + 1] + 0.5) / 16
            paint(state, x, y, threshold)
        end
    end
    return batch:save(output)
end

local function opaque_color(rgb)
    return rgba.rgba(rgb[1], rgb[2], rgb[3], 255)
end

function effects.apply_dither_gradient(args, output)
    local start, finish = opaque_color(args.start), opaque_color(args.finish)
    local span = args.horizontal and args.width or args.height
    return dither_region(args, output, function(state, x, y, threshold)
        local offset = args.horizontal and x - args.x or y - args.y
        local fraction = offset / math.max(1, span - 1)
        state:put(x, y, fraction >= threshold and finish or start)
    end)
end

function effects.apply_dither_pattern(args, output)
    local first, second = opaque_color(args.first), opaque_color(args.second)
    return dither_region(args, output, function(state, x, y, threshold)
        state:put(x, y, args.density > threshold and second or first)
    end)
end

function effects.draw_dither_detail(args, output)
    local red, green, blue = table.unpack(args.rgb)
    return dither_region(args, output, function(state, x, y, threshold)
        local alpha = rgba.rgbaA(state:get(x, y))
        if alpha > 0 and args.density > threshold then
            state:put(x, y, rgba.rgba(red, green, blue, alpha))
        end
    end)
end

return effects
