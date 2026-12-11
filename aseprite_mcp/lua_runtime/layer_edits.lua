local layers = require("lua_runtime.layers")
local project = require("lua_runtime.project")
local edits = {}

function edits.delete_layer(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local target = layers.require_existing(sprite, args.layer_name)
    if #sprite.layers <= 1 then error("Cannot delete the only layer") end
    local path = layers.path(target)
    app.transaction(function() sprite:deleteLayer(target) end)
    return project.save(sprite, output, {path})
end

function edits.rename_layer(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local target = layers.require_existing(sprite, args.layer_name)
    app.transaction(function() target.name = args.new_name end)
    return project.save(sprite, output, {layers.path(target)})
end

function edits.duplicate_layer(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local source = layers.require_existing(sprite, args.layer_name)
    local parent = args.group ~= "" and layers.require_group(sprite, args.group) or nil
    local copy
    app.transaction(function()
        copy = sprite:newLayer()
        copy.name = args.new_name
        copy.opacity = source.opacity
        copy.blendMode = source.blendMode
        copy.parent = parent or source.parent
        if not parent then copy.stackIndex = source.stackIndex + 1 end
        for _, frame in ipairs(sprite.frames) do
            local cel = source:cel(frame)
            if cel then
                local copied_cel = sprite:newCel(copy, frame, cel.image:clone(), cel.position)
                copied_cel.opacity = cel.opacity
            end
        end
    end)
    return project.save(sprite, output, {layers.path(copy)})
end

function edits.reorder_layer(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local target = layers.require_existing(sprite, args.layer_name)
    if args.position > #sprite.layers then error("Position out of range") end
    app.transaction(function() target.stackIndex = args.position end)
    return project.save(sprite, output, {layers.path(target)})
end

function edits.set_layer_blend_mode(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local target = layers.require_existing(sprite, args.layer_name)
    app.transaction(function() target.blendMode = BlendMode[args.blend] end)
    return project.save(sprite, output, {layers.path(target)})
end

function edits.merge_layer_down(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local target = layers.require_existing(sprite, args.layer_name)
    if target.stackIndex <= 1 then error("Layer is the bottom layer; nothing to merge into") end
    local path = layers.path(target)
    app.activeLayer = target
    app.command.MergeDownLayer()
    return project.save(sprite, output, {path})
end

function edits.flatten_sprite(_, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    app.transaction(function() sprite:flatten() end)
    return project.save(sprite, output, {})
end

return edits
