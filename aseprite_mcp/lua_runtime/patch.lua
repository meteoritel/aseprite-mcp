local cels = require("lua_runtime.cels")
local layers = require("lua_runtime.layers")
local project = require("lua_runtime.project")
local patch = {}

local function stamp(sprite, args, output, source)
    local frame = cels.require_frame(sprite, args.frame_index)
    local target
    app.transaction(function()
        target = layers.require_leaf(sprite, args.layer_name, args.create_if_missing)
        local cel = cels.require_cel(sprite, target, frame, args.create_if_missing)
        local image = cels.normalize(sprite, cel)
        image:drawImage(source, Point(args.x, args.y), 255, BlendMode.NORMAL)
    end)
    return project.save(sprite, output, {layers.path(target)})
end

function patch.stamp_ui_patch(args, output)
    local sprite = assert(app.activeSprite, "no active project; call create_canvas (step 1) first")
    if sprite.colorMode ~= ColorMode.RGB then
        error("UI panel tools require RGB mode; call set_color_mode(mode='rgb') (step 2) first.")
    end
    local source = assert(Image{fromFile = args.image}, "Could not load generated UI patch image")
    return stamp(sprite, args, output, source)
end

function patch.stamp_text(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local source = assert(Image{fromFile = args.image}, "Could not load rendered text")
    return stamp(sprite, args, output, source)
end

return patch
