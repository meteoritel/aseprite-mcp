local cels = require("lua_runtime.cels")
local layers = require("lua_runtime.layers")
local project = require("lua_runtime.project")
local palette = require("lua_runtime.palette")
local slices = require("lua_runtime.slices")
local canvas = {}

local function build_group(sprite, spec, parent)
    local group = sprite:newGroup()
    group.name = spec.name
    if parent then group.parent = parent end
    for _, child in ipairs(spec.layers) do
        if type(child) == "string" then
            local layer = sprite:newLayer()
            layer.name = child
            layer.parent = group
        else
            build_group(sprite, child, group)
        end
    end
end

function canvas.new_sprite(args)
    local sprite = Sprite(args.width, args.height)
    local initial = args.initial_layers
    if args.layer_groups then
        local default_layer = sprite.layers[1]
        for _, name in ipairs(initial) do
            sprite:newLayer().name = name
        end
        for _, group in ipairs(args.layer_groups) do
            build_group(sprite, group, nil)
        end
        sprite:deleteLayer(default_layer)
    elseif #initial > 0 then
        sprite.layers[1].name = initial[1]
        for index = 2, #initial do
            sprite:newLayer().name = initial[index]
        end
    end
    return sprite
end

local function collect_paths(siblings, paths)
    local first_image_layer
    for _, layer in ipairs(siblings) do
        local path = layers.path(layer)
        project.record_target(paths, path)
        if layer.isGroup then
            local child_image_layer = collect_paths(layer.layers, paths)
            first_image_layer = first_image_layer or child_image_layer
        elseif layer.isImage and not first_image_layer then
            first_image_layer = path
        end
    end
    return first_image_layer
end

function canvas.create_canvas(args, output)
    local sprite = canvas.new_sprite(args)
    for _, name in ipairs(args.overlay_layers or {}) do
        sprite:newLayer().name = name
    end
    if args.palette then palette.set(sprite, args.palette) end
    for name, rect in pairs(args.slots or {}) do
        sprite:newSlice(Rectangle(rect.x, rect.y, rect.width, rect.height)).name = name
    end
    for _, stamp in ipairs(args.stamps or {}) do
        local target = layers.require_existing(sprite, stamp.layer_path)
        if target.isGroup or target.isTilemap then
            error("Stamp target must be a leaf image layer: " .. layers.ref_text(stamp.layer_path))
        end
        local img = assert(Image {fromFile = stamp.image_path}, "Could not load staged PNG: " .. stamp.image_path)
        sprite:newCel(target, 1, img, Point(stamp.x or 0, stamp.y or 0))
    end
    for _, hidden_path in ipairs(args.hidden_layers or {}) do
        local target = layers.require_existing(sprite, hidden_path)
        target.isVisible = false
    end
    if args.model_spec then
        sprite.properties("aseprite_mcp").minecraft_model = args.model_spec
    end
    local paths = {}
    local first_image_layer = collect_paths(sprite.layers, paths)
    return project.save(sprite, output, paths, {
        palette_size = #sprite.palettes[1],
        first_image_layer = first_image_layer,
    })
end

function canvas.update_model_project(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    if #sprite.frames ~= 1 then error("Model project update requires a single-frame project") end
    if sprite.colorMode ~= ColorMode.RGB then error("Model project update requires an RGB project") end

    for _, slot_name in ipairs(args.preserved_slots or {}) do
        slices.require_bounded(sprite, slot_name)
    end
    for _, added in ipairs(args.added_slots or {}) do
        if slices.find(sprite, added.name, false) then
            error("Slice already exists for added slot: " .. added.name)
        end
        local existing_layer = layers.find(sprite, {added.name})
        if existing_layer and not existing_layer.isGroup then
            error("Top-level non-group layer conflicts with added slot group: " .. added.name)
        end
    end

    local guide = args.uv_guide
    if guide then
        local existing_guide = layers.find(sprite, {guide.layer_name})
        if existing_guide and (existing_guide.isGroup or existing_guide.isTilemap) then
            error("UV guide layer name conflicts with a group or tilemap: " .. guide.layer_name)
        end
    end

    app.transaction(function()
        if args.width > sprite.width or args.height > sprite.height then
            sprite:crop(0, 0, math.max(sprite.width, args.width), math.max(sprite.height, args.height))
        end

        for _, added in ipairs(args.added_slots or {}) do
            local rect = added.region
            sprite:newSlice(Rectangle(rect.x, rect.y, rect.width, rect.height)).name = added.name
            if not layers.find(sprite, {added.name}) then
                build_group(sprite, added.group, nil)
            end
        end

        for _, stamp in ipairs(args.stamps or {}) do
            local target = layers.require_existing(sprite, stamp.layer_path)
            if target.isGroup or target.isTilemap then
                error("Stamp target must be a leaf image layer: " .. layers.ref_text(stamp.layer_path))
            end
            local img = assert(Image {fromFile = stamp.image_path}, "Could not load staged PNG: " .. stamp.image_path)
            sprite:newCel(target, 1, img, Point(stamp.x or 0, stamp.y or 0))
        end

        for _, slot_name in ipairs(args.remove_slots or {}) do
            local slice = slices.find(sprite, slot_name, false)
            if slice then sprite:deleteSlice(slice) end
            local group = layers.find(sprite, {slot_name})
            if group and group.isGroup and #sprite.layers > 1 then
                sprite:deleteLayer(group)
            end
        end

        if guide then
            local guide_layer = layers.find(sprite, {guide.layer_name})
            if not guide_layer then
                guide_layer = sprite:newLayer()
                guide_layer.name = guide.layer_name
            end
            local old_cel = guide_layer:cel(1)
            if old_cel then sprite:deleteCel(old_cel) end
            local img = assert(Image {fromFile = guide.image_path}, "Could not load staged UV guide PNG: " .. guide.image_path)
            sprite:newCel(guide_layer, 1, img, Point(0, 0))
            guide_layer.isVisible = false
        elseif args.remove_uv_guide_layer then
            local old_guide = layers.find(sprite, {args.remove_uv_guide_layer})
            if old_guide and old_guide.isImage and #sprite.layers > 1 then
                sprite:deleteLayer(old_guide)
            end
        end

        sprite.properties("aseprite_mcp").minecraft_model = args.model_spec
    end)

    local paths = {}
    local first_image_layer = collect_paths(sprite.layers, paths)
    return project.save(sprite, output, paths, {
        palette_size = #sprite.palettes[1],
        first_image_layer = first_image_layer,
    })
end

function canvas.create_atlas_project(args, output)
    local pixels = assert(Image {fromFile = args.image_path}, "Could not load prepared RGBA atlas PNG")

    local layer_paths, group_paths, slice_names, regions = {}, {}, {}, {}
    for index, entry in ipairs(args.regions) do
        local label = "Region " .. index .. " " .. layers.ref_text(entry.layer_path) .. ": "
        local rect = entry.source
        if not slices.inside_canvas(pixels, rect) then error(label .. "source rectangle is outside the PNG") end
        local origin = entry.destination or rect
        local target = {x = origin.x, y = origin.y, width = rect.width, height = rect.height}
        if not slices.inside_canvas(pixels, target) then error(label .. "destination is outside the canvas") end
        local path = {}
        for depth, segment in ipairs(entry.layer_path) do
            path[depth] = segment
            local key = json.encode(path)
            if layer_paths[key] then error(label .. "layer path conflicts with another region") end
            if depth == #entry.layer_path then
                if group_paths[key] then error(label .. "layer path is already a group") end
                layer_paths[key] = true
            else
                group_paths[key] = true
            end
        end
        local definition = entry.slice
        if definition then
            if slice_names[definition.name] then error(label .. "duplicate slice " .. definition.name) end
            slice_names[definition.name] = true
            if definition.center and not slices.inside_canvas(rect, definition.center) then
                error(label .. "center is outside slice " .. definition.name)
            end
        end
        regions[index] = {source = rect, target = target, path = path, slice = definition}
    end

    local sprite = Sprite(pixels.width, pixels.height, ColorMode.RGB)
    local default_layer = sprite.layers[1]
    local groups, targets = {}, {}
    app.transaction(function()
        for _, entry in ipairs(regions) do
            local parent = sprite
            local prefix = {}
            for index = 1, #entry.path - 1 do
                local name = entry.path[index]
                prefix[index] = name
                local key = json.encode(prefix)
                local group = groups[key]
                if not group then
                    group = sprite:newGroup()
                    group.name = name
                    group.parent = parent
                    groups[key] = group
                end
                parent = group
            end
            local layer = sprite:newLayer()
            layer.name = entry.path[#entry.path]
            layer.parent = parent
            local rect, target = entry.source, entry.target
            local image = Image(rect.width, rect.height, ColorMode.RGB)
            image:drawImage(pixels, Point(-rect.x, -rect.y))
            sprite:newCel(layer, 1, image, Point(target.x, target.y))
            targets[#targets + 1] = entry.path

            local definition = entry.slice
            if definition then
                local slice = sprite:newSlice(Rectangle(target.x, target.y, target.width, target.height))
                slice.name = definition.name
                local center = definition.center
                if center then slice.center = Rectangle(center.x, center.y, center.width, center.height) end
            end
        end
        sprite:deleteLayer(default_layer)
    end)
    return project.save(sprite, output, targets)
end

local function add_layer(sprite, output, name, parent_ref, new_layer)
    local parent
    if parent_ref then
        parent = layers.find(sprite, parent_ref)
        if not parent then
            error("Group '" .. layers.ref_text(parent_ref) .. "' not found. Existing layers: [" .. layers.names(sprite)
                .. "]; call add_group (step 2) first, or inspect groups with get_sprite_info (step 3).")
        end
        if not parent.isGroup then error("Target is not a group") end
    end

    local layer
    app.transaction(function()
        layer = new_layer(sprite)
        layer.name = name
        if parent then layer.parent = parent end
    end)
    return project.save(sprite, output, {layers.path(layer)})
end

function canvas.add_layer(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    return add_layer(sprite, output, args.layer_name, args.group, sprite.newLayer)
end

function canvas.add_group(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    return add_layer(sprite, output, args.group_name, args.parent_group, sprite.newGroup)
end

return canvas
