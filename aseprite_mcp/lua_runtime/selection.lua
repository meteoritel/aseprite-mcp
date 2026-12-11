local cels = require("lua_runtime.cels")
local layers = require("lua_runtime.layers")
local project = require("lua_runtime.project")
local selection = {}
local rgba = app.pixelColor

local function bounds(image, args)
    return math.max(0, args.x), math.max(0, args.y), math.min(image.width, args.x + args.width),
        math.min(image.height, args.y + args.height)
end

local function snapshot(image, args)
    local left, top, right, bottom = bounds(image, args)
    local saved = {}
    for y = top, bottom - 1 do
        for x = left, right - 1 do
            local pixel = image:getPixel(x, y)
            if rgba.rgbaA(pixel) > 0 then
                saved[#saved + 1] = {args.dest_x + x - args.x, args.dest_y + y - args.y, pixel}
            end
        end
    end
    return saved
end

local function paste(image, pixels)
    for _, pixel in ipairs(pixels) do
        image:putPixel(table.unpack(pixel))
    end
end

local function clear(image, args)
    local left, top, right, bottom = bounds(image, args)
    for y = top, bottom - 1 do
        for x = left, right - 1 do
            image:putPixel(x, y, 0)
        end
    end
end

function selection.move_region(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local frame = cels.require_frame(sprite, args.frame_index)
    local target = layers.require_existing(sprite, args.layer_name)
    app.transaction(function()
        local cel = cels.require_cel(sprite, target, frame, false)
        local image = cels.normalize(sprite, cel)
        local pixels = snapshot(image, args)
        clear(image, args)
        paste(image, pixels)
    end)
    return project.save(sprite, output, {layers.path(target)})
end

function selection.copy_region(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    if args.frame_index < 1 or args.frame_index > #sprite.frames then error("Source frame index out of range") end
    if args.target_frame < 1 or args.target_frame > #sprite.frames then error("Target frame index out of range") end
    local source_frame, target_frame = sprite.frames[args.frame_index], sprite.frames[args.target_frame]
    local source = layers.require_existing(sprite, args.layer_name)
    local target = layers.require_existing(sprite, args.target_layer_name)
    local paths = {layers.path(source)}
    project.record_target(paths, layers.path(target))
    app.transaction(function()
        local original = assert(source:cel(source_frame), "No cel at source layer/frame")
        local pixels = snapshot(cels.normalize(sprite, original), args)
        local destination = cels.require_cel(sprite, target, target_frame, true)
        paste(cels.normalize(sprite, destination), pixels)
    end)
    return project.save(sprite, output, paths)
end

function selection.erase_region(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local frame = cels.require_frame(sprite, args.frame_index)
    local target = layers.require_existing(sprite, args.layer_name)
    app.transaction(function()
        local cel = cels.require_cel(sprite, target, frame, false)
        clear(cels.normalize(sprite, cel), args)
    end)
    return project.save(sprite, output, {layers.path(target)})
end

function selection.erase_color(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local frame = cels.require_frame(sprite, args.frame_index)
    local target = layers.require_existing(sprite, args.layer_name)
    local image = cels.require_cel(sprite, target, frame, false).image
    local r, g, b = table.unpack(args.rgb)
    local count = 0
    app.transaction(function()
        for y = 0, image.height - 1 do
            for x = 0, image.width - 1 do
                local value = image:getPixel(x, y)
                if rgba.rgbaA(value) > 0 and math.abs(rgba.rgbaR(value) - r) <= args.tolerance
                    and math.abs(rgba.rgbaG(value) - g) <= args.tolerance
                    and math.abs(rgba.rgbaB(value) - b) <= args.tolerance then
                    image:putPixel(x, y, 0)
                    count = count + 1
                end
            end
        end
    end)
    return project.save(sprite, output, {layers.path(target)}, count)
end

return selection
