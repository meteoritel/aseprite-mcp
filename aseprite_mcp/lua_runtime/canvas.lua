local cels = require("lua_runtime.cels")
local layers = require("lua_runtime.layers")
local project = require("lua_runtime.project")
local palette = require("lua_runtime.palette")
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
    for _, layer in ipairs(siblings) do
        project.record_target(paths, layers.path(layer))
        if layer.isGroup then
            collect_paths(layer.layers, paths)
        end
    end
end

function canvas.create_canvas(args, output)
    local sprite = canvas.new_sprite(args)
    if args.palette then palette.set(sprite, args.palette) end
    local paths = {}
    collect_paths(sprite.layers, paths)
    return project.save(sprite, output, paths, #sprite.palettes[1])
end

local function add_layer(sprite, output, name, parent_ref, new_layer)
    local parent
    if parent_ref ~= "" then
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

function canvas.add_frame(_, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    app.transaction(function() sprite:newFrame() end)
    return project.save(sprite, output, {})
end

function canvas.set_frame_duration(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local frame = cels.require_frame(sprite, args.frame_index)
    app.transaction(function() frame.duration = args.duration_ms / 1000 end)
    return project.save(sprite, output, {})
end

return canvas
