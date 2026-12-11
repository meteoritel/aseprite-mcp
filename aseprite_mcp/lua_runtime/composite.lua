local layers = require("lua_runtime.layers")
local composite = {}

function composite.flatten_visible(spr, layer_path)
    local clone = Sprite(spr)

    -- flatten() needs a layer to produce, and this also keeps the sprite from
    -- reaching zero layers while the hidden ones are being deleted.
    local keep = clone:newLayer()
    keep.name = "__visible_only__"

    local doomed = {}
    local function scan(siblings, depth)
        local selected = layer_path and layer_path[depth]
        for _, layer in ipairs(siblings) do
            if not layer.isVisible or (selected and layer.name ~= selected) then
                doomed[#doomed + 1] = layer
            elseif layer.isGroup then
                -- A hidden group takes its children with it, so do not descend
                -- into it: they would be collected twice and the second delete
                -- would fail.
                scan(layer.layers, depth + 1)
            end
        end
    end
    scan(clone.layers, 1)
    for _, layer in ipairs(doomed) do clone:deleteLayer(layer) end

    clone:flatten()
    return clone
end

function composite.flattened_frame(clone, frame_index, bounds)
    local img = Image(bounds.width, bounds.height, ColorMode.RGB)
    local layer = clone.layers[#clone.layers]
    local cel = layer:cel(clone.frames[frame_index])
    if cel then
        img:drawImage(cel.image, Point(cel.position.x - bounds.x, cel.position.y - bounds.y))
    end
    return img
end

function composite.frame(spr, frame_idx, layer_path)
    local previous = app.activeSprite
    local clone = composite.flatten_visible(spr, layer_path)
    local img = composite.flattened_frame(clone, frame_idx, spr.bounds)
    clone:close()
    app.activeSprite = previous
    return img
end

function composite.visible_bounds(image)
    local left, top, right, bottom = image.width, image.height, -1, -1
    local alpha = app.pixelColor.rgbaA
    for y = 0, image.height - 1 do
        for x = 0, image.width - 1 do
            if alpha(image:getPixel(x, y)) > 0 then
                left, top = math.min(left, x), math.min(top, y)
                right, bottom = math.max(right, x), math.max(bottom, y)
            end
        end
    end
    if right >= left then
        return Rectangle(left, top, right - left + 1, bottom - top + 1)
    end
end

function composite.group_item(sprite, container, item_name)
    local path = layers.path(container)
    path[#path + 1] = item_name
    local label = layers.ref_text(path)
    local layer = layers.require_existing(sprite, path)
    if not layer.isGroup and not layer.isImage then
        error("Expected an image layer or group: " .. label)
    end
    local image = composite.frame(sprite, 1, path)
    return image, assert(composite.visible_bounds(image), "No visible pixels for " .. label)
end

return composite
