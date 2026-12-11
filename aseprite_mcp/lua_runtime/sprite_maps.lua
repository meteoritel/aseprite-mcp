local canvas = require("lua_runtime.canvas")
local cels = require("lua_runtime.cels")
local layers = require("lua_runtime.layers")
local palette = require("lua_runtime.palette")
local project = require("lua_runtime.project")
local maps = {}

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
            bindings[index] = {binding = binding, frame = frame}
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
    local changed = false
    app.transaction(function()
        for index, edit in ipairs(edits) do
            local ok, message = pcall(function()
                if #edit.pixels == 0 then return end
                local target = bindings[index]
                local binding = target.binding
                local layer = binding.layer or layers.require_leaf(sprite, binding.ref, true)
                binding.layer = layer
                project.record_target(paths, layers.path(layer))

                local cel = cels.require_cel(sprite, layer, target.frame, edit.create)
                local image = cels.normalize(sprite, cel)
                for _, pixel in ipairs(edit.pixels) do
                    local x, y, r, g, b, a = table.unpack(pixel)
                    if x >= 0 and y >= 0 and x < sprite.width and y < sprite.height then
                        image:putPixel(x, y, app.pixelColor.rgba(r, g, b, a))
                    end
                end
                changed = true
            end)
            if not ok then error("maps[" .. (index - 1) .. "]: " .. message) end
        end
        if #colors > 0 then
            palette.set(sprite, colors)
            changed = true
        end
    end)
    return changed, paths
end

function maps.draw_sprite_maps(args, output)
    local sprite = assert(app.activeSprite, "no active project; call create_canvas (step 1) first")
    local changed, paths = apply_maps(sprite, args.edits, args.palette)
    if not changed then return {changed = false, layer_paths = paths} end
    return project.save(sprite, output, paths)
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
