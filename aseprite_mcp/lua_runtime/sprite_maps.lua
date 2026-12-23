local canvas = require("lua_runtime.canvas")
local cels = require("lua_runtime.cels")
local layers = require("lua_runtime.layers")
local palette = require("lua_runtime.palette")
local project = require("lua_runtime.project")
local slices = require("lua_runtime.slices")
local maps = {}
local rgba = app.pixelColor

local function visible_equal(first, second)
    local first_alpha, second_alpha = rgba.rgbaA(first), rgba.rgbaA(second)
    if first_alpha == 0 or second_alpha == 0 then return first_alpha == second_alpha end
    return first == second
end

local function bind_targets(sprite, edits)
    local planned_layers, planned_cels, bindings = {}, {}, {}
    for index, edit in ipairs(edits) do
        local ok, message = pcall(function()
            local frame = cels.require_frame(sprite, edit.frame)
            local target = layers.find(sprite, edit.layer)
            local path = target and layers.path(target) or (type(edit.layer) == "table" and edit.layer or {edit.layer})
            local key = json.encode(path)
            local binding = target and {layer = target} or planned_layers[key] or {ref = edit.layer}

            if not target then
                if not planned_layers[key] and (not edit.create or not layers.creatable_name(edit.layer)) then
                    error("Layer " .. layers.ref_text(edit.layer) .. " not found; call add_group / add_layer (step 2) first before targeting nested paths or create_if_missing=false")
                end
                if #edit.pixels > 0 then planned_layers[key] = binding end
            elseif target.isGroup or target.isTilemap then
                error("Sprite maps require a leaf image layer")
            end
            local cel_key = key .. ":" .. edit.frame
            if not edit.create and not planned_cels[cel_key] and (not target or not target:cel(frame)) then
                error("No cel on requested layer/frame; draw on it first (step 2) or omit create_if_missing=false")
            end
            if #edit.pixels > 0 then planned_cels[cel_key] = true end
            bindings[index] = {binding = binding, frame = frame, path = path}
        end)
        if not ok then error("maps[" .. (index - 1) .. "] " .. layers.ref_text(edit.layer) .. ": " .. message) end
    end
    return bindings
end

local function apply_maps(sprite, edits, colors)
    if sprite.colorMode ~= ColorMode.RGB then
        error("Sprite maps require RGB mode; call set_color_mode(mode='rgb') (step 2) first.")
    end
    local bindings = bind_targets(sprite, edits)
    local paths = {}
    local patches = {}
    local origins, readers = {}, {}
    local structural_changes = false
    local palette_changed = false
    local net_changed = false
    app.transaction(function()
        for index, edit in ipairs(edits) do
            local ok, message = pcall(function()
                local target = bindings[index]
                local binding = target.binding
                local layer = binding.layer
                local result = {
                    index = index - 1, layer_path = layer and layers.path(layer) or target.path,
                    frame_index = edit.frame, transparent_skipped = edit.transparent_skipped or 0,
                    outside_canvas = 0, identical_pixels = 0, changed_pixels = 0, structural_changes = {},
                }
                local rect = edit.slice_name and slices.require_bounded(sprite, edit.slice_name).bounds
                result.slice_name = edit.slice_name
                result.outside_slice = 0
                local in_bounds = {}
                for _, pixel in ipairs(edit.pixels) do
                    local x, y = pixel[1], pixel[2]
                    if rect then x, y = x + rect.x, y + rect.y end
                    if x < 0 or y < 0 or x >= sprite.width or y >= sprite.height then
                        result.outside_canvas = result.outside_canvas + 1
                    elseif rect and not slices.contains_pixel(rect, x, y) then
                        result.outside_slice = result.outside_slice + 1
                    else
                        in_bounds[#in_bounds + 1] = {x, y, table.unpack(pixel, 3)}
                    end
                end
                if #edit.pixels == 0 then
                    result.status = "transparent_skipped"
                elseif #in_bounds == 0 then
                    result.status = result.outside_slice > 0 and "outside_slice" or "outside_canvas"
                else
                    local cel = layer and layer:cel(target.frame) or nil
                    local working = Image(sprite.width, sprite.height, ColorMode.RGB)
                    if cel then working:drawImage(cel.image, cel.position) end
                    local key = json.encode(layer and layers.path(layer) or target.path) .. ":" .. edit.frame
                    origins[key] = origins[key] or {}
                    local bounds
                    for _, pixel in ipairs(in_bounds) do
                        local x, y, r, g, b, a = table.unpack(pixel)
                        local position = x .. "," .. y
                        if not origins[key][position] then
                            origins[key][position] = {x = x, y = y, pixel = working:getPixel(x, y)}
                        end
                        local before = working:getPixel(x, y)
                        working:putPixel(x, y, rgba.rgba(r, g, b, a))
                        local after = working:getPixel(x, y)
                        if visible_equal(before, after) then
                            result.identical_pixels = result.identical_pixels + 1
                        else
                            result.changed_pixels = result.changed_pixels + 1
                            bounds = bounds or {min_x = x, min_y = y, max_x = x, max_y = y}
                            bounds.min_x = math.min(bounds.min_x, x)
                            bounds.min_y = math.min(bounds.min_y, y)
                            bounds.max_x = math.max(bounds.max_x, x)
                            bounds.max_y = math.max(bounds.max_y, y)
                        end
                    end
                    if result.changed_pixels > 0 then
                        if not layer then
                            layer = layers.require_leaf(sprite, binding.ref, true)
                            binding.layer = layer
                            result.structural_changes[#result.structural_changes + 1] = "created_layer"
                        end
                        if cel then
                            if cel.position.x ~= 0 or cel.position.y ~= 0
                                or cel.image.width ~= sprite.width or cel.image.height ~= sprite.height then
                                result.structural_changes[#result.structural_changes + 1] = "normalized_cel"
                            end
                            cel.image = working
                            cel.position = Point(0, 0)
                        else
                            cel = sprite:newCel(layer, target.frame, working, Point(0, 0))
                            result.structural_changes[#result.structural_changes + 1] = "created_cel"
                        end
                        if #result.structural_changes > 0 then structural_changes = true end
                        result.layer_path = layers.path(layer)
                        readers[key] = {layer = layer, frame = target.frame}
                        project.record_target(paths, result.layer_path)
                        result.changed_bounds = {x = bounds.min_x, y = bounds.min_y,
                            width = bounds.max_x - bounds.min_x + 1, height = bounds.max_y - bounds.min_y + 1}
                    else
                        result.status = "identical"
                    end
                    if result.status == nil then result.status = "changed" end
                end
                patches[#patches + 1] = result
            end)
            if not ok then error("maps[" .. (index - 1) .. "]: " .. message) end
        end
        if #colors > 0 then
            palette.set(sprite, colors)
            palette_changed = true
        end
        for key, cells in pairs(origins) do
            local reader = readers[key]
            if reader then
                local cel = reader.layer:cel(reader.frame)
                local image, position = cel.image, cel.position
                for _, entry in pairs(cells) do
                    local local_x, local_y = entry.x - position.x, entry.y - position.y
                    local current = 0
                    if local_x >= 0 and local_y >= 0 and local_x < image.width and local_y < image.height then
                        current = image:getPixel(local_x, local_y)
                    end
                    if not visible_equal(entry.pixel, current) then net_changed = true; break end
                end
            end
            if net_changed then break end
        end
    end)
    local committed = palette_changed or structural_changes or net_changed
    local result = {write_status = committed and "committed" or "unchanged", patches = patches,
        palette_changed = palette_changed}
    if not committed then paths = {} end
    return committed, paths, result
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
