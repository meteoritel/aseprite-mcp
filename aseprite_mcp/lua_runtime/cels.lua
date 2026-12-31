local cels = {}

function cels.require_frame(sprite, index)
    if index < 1 or index > #sprite.frames then
        error("Frame index " .. index .. " out of range (sprite has " .. #sprite.frames
            .. " frame(s), 1-based); call add_frames (step 2) or use call_tool for copy_frame first")
    end
    return sprite.frames[index]
end

function cels.require_cel(sprite, layer, frame, create)
    local cel = layer:cel(frame)
    if not cel and create then
        cel = sprite:newCel(layer, frame, Image(sprite.width, sprite.height, sprite.colorMode), Point(0, 0))
    end
    if not cel then
        error("No cel on layer '" .. layer.name .. "' at frame " .. frame.frameNumber
            .. "; check the target with get_sprite_info; to create a cel, draw with draw_sprite_maps or use call_tool for create_cel")
    end
    return cel
end

function cels.is_linked(cel)
    local image_id = cel.image.id
    for _, other in ipairs(cel.layer.cels) do
        if other ~= cel and other.image.id == image_id then return true end
    end
    return false
end

function cels.replace_linked(cel, image, position)
    -- cel.image changes every link, and UnlinkCel depends on a UI range unavailable in batch mode.
    local layer, frame = cel.layer, cel.frame
    local opacity, z_index = cel.opacity, cel.zIndex
    local color, data = cel.color, cel.data
    local replacement = layer.sprite:newCel(layer, frame, image, position)
    replacement.opacity = opacity
    replacement.zIndex = z_index
    replacement.color = color
    replacement.data = data
    return replacement
end

return cels
