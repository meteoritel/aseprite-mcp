local cel_edits = require("lua_runtime.cel_edit")
local patch = {}

local function stamp(sprite, args, output, source)
    local batch = cel_edits.batch(sprite)
    local state = batch:state(args.layer_name, args.frame_index, args.create_if_missing)
    state:blend(source, args.x, args.y)
    return batch:save(output)
end

function patch.stamp_ui_patch(args, output)
    local sprite = assert(app.activeSprite, "no active project; call create_canvas (step 1) first")
    if sprite.colorMode ~= ColorMode.RGB then
        error("UI panel tools require RGB mode; to convert a working copy, use call_tool for set_color_mode with mode='rgb'.")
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
