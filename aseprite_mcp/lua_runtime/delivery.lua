local cels = require("lua_runtime.cels")
local layers = require("lua_runtime.layers")
local project = require("lua_runtime.project")
local slices = require("lua_runtime.slices")
local delivery = {}

function delivery.copy_sprite(_, output)
    return project.save(assert(app.activeSprite, "No active sprite"), output, {})
end

function delivery.snapshot_slices(args)
    local sprite = assert(app.activeSprite, "No active sprite")
    if #sprite.frames ~= 1 then error("Slice texture export requires a single-frame project") end
    local boxes = slices.crop_boxes(sprite, args.names)
    sprite:saveCopyAs(args.path)
    return {size = {sprite.width, sprite.height}, regions = boxes}
end

function delivery.import_image_as_layer(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local frame = cels.require_frame(sprite, args.frame_index)
    local source = assert(Image {fromFile = args.image_path}, "Could not load image")
    local layer
    app.transaction(function()
        layer = layers.require_leaf(sprite, args.layer_name, true)
        local cel = cels.require_cel(sprite, layer, frame, true)
        local image = cels.normalize(sprite, cel)
        image:drawImage(source, Point(args.x, args.y))
    end)
    return project.save(sprite, output, {layers.path(layer)})
end

return delivery
