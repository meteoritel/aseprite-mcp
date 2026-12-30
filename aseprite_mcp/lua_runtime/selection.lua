local cel_edits = require("lua_runtime.cel_edit")
local layers = require("lua_runtime.layers")
local selection = {}
local rgba = app.pixelColor

local function snapshot(source, args)
    local saved = {}
    local left, top = math.max(args.x, 0), math.max(args.y, 0)
    local right = math.min(source.sprite.width, args.x + args.width)
    local bottom = math.min(source.sprite.height, args.y + args.height)
    for y = top, bottom - 1 do
        for x = left, right - 1 do
            local pixel = source:get(x, y)
            if rgba.rgbaA(pixel) > 0 then
                saved[#saved + 1] = {args.dest_x + x - args.x, args.dest_y + y - args.y, pixel}
            end
        end
    end
    return saved
end

local function paste(state, saved)
    for _, pixel in ipairs(saved) do
        state:put(table.unpack(pixel))
    end
end

function selection.move_region(args, output)
    local batch = cel_edits.batch(assert(app.activeSprite, "No active sprite"))
    local state = batch:state(args.layer_name, args.frame_index, false)
    local saved = snapshot(state, args)
    state:clear(args)
    paste(state, saved)
    return batch:save(output)
end

function selection.copy_region(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local batch = cel_edits.batch(sprite)
    local source = batch:state(args.layer_name, args.frame_index, false)
    layers.require_existing(sprite, args.target_layer_name)
    local destination = batch:state(args.target_layer_name, args.target_frame, true)
    paste(destination, snapshot(source, args))
    return batch:save(output)
end

function selection.erase_region(args, output)
    local batch = cel_edits.batch(assert(app.activeSprite, "No active sprite"))
    local state = batch:state(args.layer_name, args.frame_index, false)
    state:clear(args)
    return batch:save(output)
end

function selection.erase_color(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local batch = cel_edits.batch(sprite)
    local state = batch:state(args.layer_name, args.frame_index, false)
    local r, g, b = table.unpack(args.rgb)
    local count = 0
    local right = math.min(sprite.width, state.origin.x + state.image.width)
    local bottom = math.min(sprite.height, state.origin.y + state.image.height)
    for y = math.max(0, state.origin.y), bottom - 1 do
        for x = math.max(0, state.origin.x), right - 1 do
            local value = state:get(x, y)
            if rgba.rgbaA(value) > 0 and math.abs(rgba.rgbaR(value) - r) <= args.tolerance
                and math.abs(rgba.rgbaG(value) - g) <= args.tolerance
                and math.abs(rgba.rgbaB(value) - b) <= args.tolerance then
                state:put(x, y, 0)
                count = count + 1
            end
        end
    end
    return batch:save(output, count)
end

return selection
