local cels = require("lua_runtime.cels")
local layers = require("lua_runtime.layers")
local project = require("lua_runtime.project")
local filters = {}

local function apply_filter(args, output, command)
    local sprite = assert(app.activeSprite, "No active sprite")
    local frame = cels.require_frame(sprite, args.frame_index)
    local target = layers.require_leaf(sprite, args.layer_name, false)
    cels.require_cel(sprite, target, frame, false)
    app.activeFrame = frame
    app.activeLayer = target

    local region = args.region
    if region then
        sprite.selection = Selection(Rectangle(region.x, region.y, region.width, region.height))
    end
    app.transaction(command)
    if region then
        sprite.selection:deselect()
    end
    return project.save(sprite, output, {layers.path(target)})
end

function filters.outline_native(args, output)
    return apply_filter(args, output, function()
        app.command.Outline{ui = false, color = Color(table.unpack(args.rgba)), place = args.place, matrix = args.matrix}
    end)
end

function filters.adjust_hsl_native(args, output)
    return apply_filter(args, output, function()
        app.command.HueSaturation{ui = false, hue = args.hue, saturation = args.saturation, lightness = args.lightness, alpha = 0}
    end)
end

function filters.adjust_brightness_contrast(args, output)
    return apply_filter(args, output, function()
        app.command.BrightnessContrast{ui = false, brightness = args.brightness, contrast = args.contrast}
    end)
end

function filters.invert_colors(args, output)
    return apply_filter(args, output, function()
        app.command.InvertColor{ui = false}
    end)
end

function filters.apply_convolution(args, output)
    return apply_filter(args, output, function()
        app.command.ConvolutionMatrix{ui = false, fromResource = args.matrix}
    end)
end

function filters.extract_palette(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    app.transaction(function()
        app.command.ColorQuantization{ui = false, maxColors = args.max_colors, withAlpha = args.with_alpha}
    end)

    local palette = sprite.palettes[1]
    local colors = {}
    local transparent_index
    for index = 0, #palette - 1 do
        local color = palette:getColor(index)
        if color.alpha == 0 then
            transparent_index = transparent_index or index
        else
            colors[#colors + 1] = string.format("#%02X%02X%02X", color.red, color.green, color.blue)
        end
    end

    return project.save(sprite, output, {}, {
        colors = colors, count = #colors, transparent_index = transparent_index, palette_size = #palette,
    })
end

return filters
