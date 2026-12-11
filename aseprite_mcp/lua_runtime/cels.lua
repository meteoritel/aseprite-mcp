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
            .. "; draw pixels with draw_sprite_maps / draw_pixels_at (step 2) or call create_cel first")
    end
    return cel
end

function cels.normalize(sprite, cel)
    if cel.position.x == 0 and cel.position.y == 0
        and cel.image.width == sprite.width and cel.image.height == sprite.height then
        return cel.image
    end

    local image = Image(sprite.width, sprite.height, sprite.colorMode)
    image:drawImage(cel.image, cel.position)
    cel.image = image
    cel.position = Point(0, 0)
    return cel.image
end

function cels.unlink_for_edit(layer, cel)
    local image_id = cel.image.id
    for _, other in ipairs(layer.cels) do
        if other ~= cel and other.image.id == image_id then
            app.range:clear()
            app.activeLayer = layer
            app.activeFrame = cel.frame
            app.command.UnlinkCel()
            if cel.image.id == image_id then
                error("Could not unlink the target cel before editing its pixels")
            end
            return
        end
    end
end

return cels
