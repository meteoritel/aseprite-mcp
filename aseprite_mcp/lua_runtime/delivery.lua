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

local function animation_bounds(flattened, frame_indices)
    local union
    local sampled = {}
    for _, frame_index in ipairs(frame_indices) do
        if not sampled[frame_index] then
            sampled[frame_index] = true
            local image = composite.flattened_frame(flattened, frame_index, flattened.bounds)
            local bounds = composite.visible_bounds(image)
            if bounds then
                union = union and union:union(bounds) or bounds
            end
        end
    end
    return union
end

function delivery.export_animation_gifs(args)
    local source = assert(app.activeSprite, "No active sprite")
    local source_frames = source.frames
    local compositing_plans = {}
    local targets = {}
    for index, target in ipairs(args.targets) do
        local key = ""
        if target.group_path then
            local group = layers.require_existing(source, target.group_path)
            key = layers.ref_text(target.group_path)
            if not group.isGroup then error("Expected a layer group: " .. key) end
        end
        local plan = compositing_plans[key]
        if not plan then
            plan = {path = target.group_path, remaining = 0}
            compositing_plans[key] = plan
        end
        plan.remaining = plan.remaining + 1
        local bounds = target.slice_name and slices.require_bounded(source, target.slice_name).bounds
        targets[index] = {plan = plan, bounds = bounds, label = key, path = target.path, preview = target.preview}
    end

    local sizes = {}
    for _, target in ipairs(targets) do
        local plan = target.plan
        if not plan.flattened then
            plan.flattened = composite.flatten_visible(source, plan.path)
        end
        local bounds = target.bounds
        if not bounds then
            plan.visible_bounds = plan.visible_bounds or animation_bounds(plan.flattened, args.frames)
            bounds = assert(plan.visible_bounds, "No visible pixels in the selected frames for " .. target.label)
        end
        local preview = target.preview
        local preview_width, preview_height
        if preview then
            preview_width, preview_height = bounds.width * preview.scale, bounds.height * preview.scale
            if preview_width * preview_height > args.preview_max_pixels then
                error("GIF preview exceeds the image budget: " .. preview.path)
            end
        end
        local animation = Sprite(bounds.width, bounds.height, ColorMode.RGB)
        local layer = animation.layers[1]
        for ordinal, source_index in ipairs(args.frames) do
            local frame = ordinal == 1 and animation.frames[1] or animation:newEmptyFrame()
            frame.duration = source_frames[source_index].duration
            local image = composite.flattened_frame(plan.flattened, source_index, bounds)
            animation:newCel(layer, frame, image)
        end
        animation:saveCopyAs(target.path)
        sizes[#sizes + 1] = {bounds.width, bounds.height}
        if preview then
            animation:resize(preview_width, preview_height)
            animation:saveCopyAs(preview.path)
            sizes[#sizes + 1] = {preview_width, preview_height}
        end
        animation:close()
        plan.remaining = plan.remaining - 1
        if plan.remaining == 0 then plan.flattened:close() end
    end
    app.activeSprite = source
    return sizes
end

return delivery
