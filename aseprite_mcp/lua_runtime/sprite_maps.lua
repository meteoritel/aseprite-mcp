local cel_edits = require("lua_runtime.cel_edit")
local canvas = require("lua_runtime.canvas")
local layers = require("lua_runtime.layers")
local palette = require("lua_runtime.palette")
local project = require("lua_runtime.project")
local slices = require("lua_runtime.slices")
local maps = {}
local rgba = app.pixelColor

local function apply_patch(batch, edit, index)
    local state = batch:state(edit.layer, edit.frame, edit.create)
    local layer_missing = not state.record.layer and not state.record.created
    local cel_missing = not state.cel and not state.created
    local rect = edit.slice_name and slices.require_bounded(batch.sprite, edit.slice_name).bounds
    local result = {
        index = index - 1, layer_path = state.record.path, frame_index = edit.frame,
        transparent_skipped = edit.transparent_skipped, outside_canvas = 0, outside_slice = 0,
        identical_pixels = 0, changed_pixels = 0, structural_changes = {}, slice_name = edit.slice_name,
    }
    local left, top, right, bottom = batch.sprite.width, batch.sprite.height, 0, 0
    for _, pixel in ipairs(edit.pixels) do
        local x, y = pixel[1], pixel[2]
        if rect then x, y = x + rect.x, y + rect.y end
        if not cel_edits.in_canvas(batch.sprite, x, y) then
            result.outside_canvas = result.outside_canvas + 1
        elseif rect and not slices.contains_pixel(rect, x, y) then
            result.outside_slice = result.outside_slice + 1
        elseif state:put(x, y, rgba.rgba(table.unpack(pixel, 3))) then
            result.changed_pixels = result.changed_pixels + 1
            left, top = math.min(left, x), math.min(top, y)
            right, bottom = math.max(right, x), math.max(bottom, y)
        else
            result.identical_pixels = result.identical_pixels + 1
        end
    end

    if result.changed_pixels > 0 then
        result.status = "changed"
        result.changed_bounds = {x = left, y = top, width = right - left + 1, height = bottom - top + 1}
        if layer_missing then table.insert(result.structural_changes, "created_layer") end
        if cel_missing then table.insert(result.structural_changes, "created_cel") end
    elseif result.identical_pixels > 0 then
        result.status = "identical"
    elseif #edit.pixels == 0 then
        result.status = "transparent_skipped"
    else
        result.status = result.outside_slice > 0 and "outside_slice" or "outside_canvas"
    end
    return result
end

local function apply_maps(sprite, edits, colors)
    if sprite.colorMode ~= ColorMode.RGB then
        error("Sprite maps require RGB mode; to convert a working copy, use call_tool for set_color_mode with mode='rgb'.")
    end
    local batch = cel_edits.batch(sprite)
    local patches = {}
    for index, edit in ipairs(edits) do
        local ok, result = pcall(apply_patch, batch, edit, index)
        if not ok then error("maps[" .. (index - 1) .. "]: " .. result, 0) end
        patches[index] = result
    end
    local palette_changed = #colors > 0 and palette.changed(sprite, colors)
    local committed, paths = batch:finish(palette_changed)
    if palette_changed then palette.set(sprite, colors) end
    return committed, paths, {
        write_status = committed and "committed" or "unchanged",
        patches = patches, palette_changed = palette_changed,
    }
end

function maps.draw_sprite_maps(args, output)
    local sprite = assert(app.activeSprite, "no active project; call create_canvas (step 1) first")
    local changed, paths, result = apply_maps(sprite, args.edits, args.palette)
    if not changed then return {changed = false, layer_paths = paths, data = result} end
    return project.save(sprite, output, paths, result)
end

function maps.create_layered_sprite(args, output)
    local sprite = canvas.new_sprite(args)
    apply_maps(sprite, args.edits, args.palette)
    local paths = {}
    for _, layer in ipairs(sprite.layers) do
        project.record_target(paths, layers.path(layer))
    end
    return project.save(sprite, output, paths)
end

return maps
