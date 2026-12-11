local cels = require("lua_runtime.cels")
local composite = require("lua_runtime.composite")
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
    local selected = slices.snapshot(sprite, args.names)
    sprite:saveCopyAs(args.path)
    return {size = {sprite.width, sprite.height}, slices = selected}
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

function delivery.export_group_sprites(args)
    local sprite = assert(app.activeSprite, "No active sprite")
    if #sprite.frames ~= 1 then error("Group sprite export requires a single-frame project") end
    local container = layers.require_group(sprite, args.container_group)
    local sizes = {}
    for index, target in ipairs(args.targets) do
        local image, bounds = composite.group_item(sprite, container, target.layer_name)
        local cropped = Image(bounds.width, bounds.height, ColorMode.RGB)
        cropped:drawImage(image, Point(-bounds.x, -bounds.y))
        cropped:saveAs(target.staged_png)
        sizes[index] = {bounds.width, bounds.height}
    end
    return sizes
end

return delivery
