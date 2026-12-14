local cels = require("lua_runtime.cels")
local composite = require("lua_runtime.composite")
local layers = require("lua_runtime.layers")
local project = require("lua_runtime.project")
local slices = require("lua_runtime.slices")
local delivery = {}
local rgba = app.pixelColor

local function visible_equal(first, second)
    local first_alpha, second_alpha = rgba.rgbaA(first), rgba.rgbaA(second)
    if first_alpha == 0 or second_alpha == 0 then return first_alpha == second_alpha end
    return first == second
end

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
    if sprite.colorMode ~= ColorMode.RGB then
        error("Import requires an RGB project; call set_color_mode(mode='rgb') (step 2) first.")
    end
    local frame = cels.require_frame(sprite, args.frame_index)
    local target_layer = layers.find(sprite, args.layer_name)
    local new_layer_name
    if target_layer then
        if target_layer.isGroup or target_layer.isTilemap then
            error("Import requires a leaf image layer: " .. layers.ref_text(args.layer_name))
        end
    else
        new_layer_name = layers.creatable_name(args.layer_name)
        if not new_layer_name then
            error("Layer " .. layers.ref_text(args.layer_name)
                .. " not found; call add_group / add_layer (step 2) first before targeting nested paths")
        end
    end
    local target_path = target_layer and layers.path(target_layer) or {new_layer_name}
    local source = assert(Image {fromFile = args.image_path}, "Could not load prepared RGBA import image")
    local cel = target_layer and target_layer:cel(frame) or nil

    local left, top = math.max(0, args.x), math.max(0, args.y)
    local right = math.min(sprite.width, args.x + source.width)
    local bottom = math.min(sprite.height, args.y + source.height)
    local overlap
    if right > left and bottom > top then
        overlap = {x = left, y = top, width = right - left, height = bottom - top}
    end

    local work = Image(sprite.width, sprite.height, ColorMode.RGB)
    if cel then work:drawImage(cel.image, cel.position) end
    local before = {}
    if overlap then
        for y = top, bottom - 1 do
            local row = {}
            for x = left, right - 1 do row[#row + 1] = work:getPixel(x, y) end
            before[#before + 1] = row
        end
    end
    work:drawImage(source, Point(args.x, args.y))

    local source_visible, target_before, target_after, changed = 0, 0, 0, 0
    if overlap then
        for y = top, bottom - 1 do
            local row = before[y - top + 1]
            for x = left, right - 1 do
                local source_pixel = source:getPixel(x - args.x, y - args.y)
                local old_pixel = row[x - left + 1]
                local new_pixel = work:getPixel(x, y)
                local source_alpha = rgba.rgbaA(source_pixel)
                if source_alpha > 0 then source_visible = source_visible + 1 end
                if rgba.rgbaA(old_pixel) > 0 then target_before = target_before + 1 end
                if rgba.rgbaA(new_pixel) > 0 then target_after = target_after + 1 end
                if not visible_equal(old_pixel, new_pixel) then changed = changed + 1 end
                if source_alpha > 0 and rgba.rgbaA(new_pixel) == 0 then
                    error("Import validation failed: visible source pixels did not land in layer '"
                        .. layers.ref_text(target_path) .. "' frame " .. args.frame_index
                        .. " at (" .. left .. "," .. top .. "," .. (right - left) .. "," .. (bottom - top)
                        .. "); the project was not saved. Re-read this region with get_sprite_map before retrying.")
                end
                if source_alpha == 255 and not visible_equal(source_pixel, new_pixel) then
                    error("Import validation failed: opaque source colors changed in layer '"
                        .. layers.ref_text(target_path) .. "' frame " .. args.frame_index
                        .. " at (" .. left .. "," .. top .. "," .. (right - left) .. "," .. (bottom - top)
                        .. "); the project was not saved. Re-read this region with get_sprite_map before retrying.")
                end
            end
        end
    end

    local outcome
    if args.prepared_visible == 0 then
        if args.source_visible > 0 and #args.transforms > 0 then
            outcome = "cleared_by_preprocessing"
        else
            outcome = "no_visible_source"
        end
    elseif not overlap or source_visible == 0 then
        outcome = "outside_canvas"
    elseif changed > 0 then
        outcome = "imported"
    else
        outcome = "unchanged"
    end
    local clipped = args.x < 0 or args.y < 0 or args.x + source.width > sprite.width
        or args.y + source.height > sprite.height
    local data = {
        write_status = changed > 0 and "committed" or "unchanged",
        outcome = outcome,
        source = {format = args.source_format, mode = args.source_mode, bit_depth = args.source_bit_depth,
            width = args.source_width, height = args.source_height, visible_pixels = args.source_visible},
        prepared = {width = source.width, height = source.height, transforms = args.transforms,
            visible_pixels = args.prepared_visible},
        target = {
            mode = "rgb",
            layer_path = target_path,
            frame_index = args.frame_index,
            x = args.x,
            y = args.y,
            has_cel = changed > 0 or cel ~= nil,
        },
        overlap = overlap and {region = overlap, source_visible = source_visible,
            target_visible_before = target_before, target_visible_after = target_after} or nil,
        clipped = clipped,
    }
    if changed == 0 then
        return {changed = false, layer_paths = {}, data = data}
    end
    app.transaction(function()
        local layer = target_layer
        if not layer then
            layer = sprite:newLayer()
            layer.name = new_layer_name
        end
        if cel then
            cel.image = work
            cel.position = Point(0, 0)
        else
            sprite:newCel(layer, frame, work, Point(0, 0))
        end
    end)
    return project.save(sprite, output, {target_path}, data)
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
