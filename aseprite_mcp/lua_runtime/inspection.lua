local layers = require("lua_runtime.layers")
local inspection = {}

local modes = {[ColorMode.RGB] = "rgb", [ColorMode.INDEXED] = "indexed", [ColorMode.GRAY] = "gray"}
local directions = {[0] = "forward", "reverse", "pingpong", "pingpong_reverse"}

local function describe_layers(siblings, entries, parent)
    for _, layer in ipairs(siblings) do
        entries[#entries + 1] = {
            name = layer.name,
            visible = layer.isVisible,
            opacity = layer.opacity or 255,
            is_group = layer.isGroup,
            path = layers.path(layer),
            type = layer.isGroup and "group" or (layer.isTilemap and "tilemap" or "image"),
            parent = parent,
        }
        if layer.isGroup then
            describe_layers(layer.layers, entries, layer.name)
        end
    end
end

function inspection.get_sprite_info()
    local sprite = assert(app.activeSprite, "No active sprite")
    local info = {
        width = sprite.width,
        height = sprite.height,
        color_mode = modes[sprite.colorMode] or "unknown",
        frames = #sprite.frames,
        durations_ms = {},
        layers = {},
        tags = {},
    }
    for _, frame in ipairs(sprite.frames) do
        info.durations_ms[#info.durations_ms + 1] = math.floor(frame.duration * 1000 + 0.5)
    end
    describe_layers(sprite.layers, info.layers, nil)
    for _, tag in ipairs(sprite.tags) do
        info.tags[#info.tags + 1] = {
            name = tag.name,
            ["from"] = tag.fromFrame.frameNumber,
            to = tag.toFrame.frameNumber,
            direction = directions[tonumber(tag.aniDir)] or tostring(tag.aniDir),
        }
    end
    return info
end

return inspection
