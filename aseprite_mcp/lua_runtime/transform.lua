local cels = require("lua_runtime.cels")
local layers = require("lua_runtime.layers")
local project = require("lua_runtime.project")
local transform = {}

local function transform_cel(args, output, apply)
    local sprite = assert(app.activeSprite, "No active sprite")
    local frame = cels.require_frame(sprite, args.frame_index)
    local layer = layers.require_existing(sprite, args.layer_name)
    local cel = cels.require_cel(sprite, layer, frame, false)
    app.transaction(function() apply(cel) end)
    return project.save(sprite, output, {layers.path(layer)})
end

function transform.flip_layer(args, output)
    return transform_cel(args, output, function(cel)
        local image = cel.image
        local original = image:clone()
        local horizontal = args.direction == "horizontal"
        for y = 0, image.height - 1 do
            for x = 0, image.width - 1 do
                local source_x = horizontal and image.width - 1 - x or x
                local source_y = horizontal and y or image.height - 1 - y
                image:putPixel(x, y, original:getPixel(source_x, source_y))
            end
        end
    end)
end

function transform.rotate_layer(args, output)
    return transform_cel(args, output, function(cel)
        local image = cel.image
        local width, height = image.width, image.height
        local angle = args.angle
        if angle == 180 then
            local original = image:clone()
            for y = 0, height - 1 do
                for x = 0, width - 1 do
                    image:putPixel(x, y, original:getPixel(width - 1 - x, height - 1 - y))
                end
            end
            return
        end

        local rotated = Image(height, width, image.colorMode)
        for y = 0, height - 1 do
            for x = 0, width - 1 do
                if angle == 90 then
                    rotated:putPixel(height - 1 - y, x, image:getPixel(x, y))
                else
                    rotated:putPixel(y, width - 1 - x, image:getPixel(x, y))
                end
            end
        end
        cel.image = rotated
    end)
end

function transform.resize_canvas(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    app.transaction(function() sprite:resize(args.width, args.height) end)
    return project.save(sprite, output, {})
end

function transform.crop_canvas(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    if args.x >= sprite.width or args.y >= sprite.height or args.x + args.width <= 0 or args.y + args.height <= 0 then
        error("Crop rect is fully outside the canvas")
    end
    app.transaction(function() sprite:crop(args.x, args.y, args.width, args.height) end)
    return project.save(sprite, output, {})
end

return transform
