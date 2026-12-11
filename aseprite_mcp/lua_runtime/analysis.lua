local cels = require("lua_runtime.cels")
local composite = require("lua_runtime.composite")
local analysis = {}

function analysis.render_onion_skin(args)
    local spr = assert(app.activeSprite, "No active sprite")
    local idx = cels.require_frame(spr, args.frame_index).frameNumber
    if spr.width * spr.height * args.scale ^ 2 > args.max_pixels then
        error("Onion-skin preview exceeds the image budget; choose a smaller scale")
    end
    local flattened = composite.flatten_visible(spr)
    local white = app.pixelColor.rgba(255, 255, 255, 255)
    local comp = Image(spr.width, spr.height, ColorMode.RGB)
    for py = 0, comp.height - 1 do
        for px = 0, comp.width - 1 do
            comp:putPixel(px, py, white)
        end
    end

    -- Ghosts: oldest first so closer frames draw on top
    for offset = math.min(args.before, idx - 1), 1, -1 do
        local image = composite.flattened_frame(flattened, idx - offset, spr.bounds)
        comp:drawImage(image, Point(0, 0), args.ghost_opacity, BlendMode.NORMAL)
    end
    for offset = math.min(args.after, #spr.frames - idx), 1, -1 do
        local image = composite.flattened_frame(flattened, idx + offset, spr.bounds)
        comp:drawImage(image, Point(0, 0), args.ghost_opacity, BlendMode.NORMAL)
    end
    comp:drawImage(composite.flattened_frame(flattened, idx, spr.bounds), Point(0, 0), 255, BlendMode.NORMAL)
    flattened:close()
    app.activeSprite = spr

    local s = args.scale
    local big = Image(comp.width * s, comp.height * s, ColorMode.RGB)
    for py = 0, comp.height - 1 do
        for px = 0, comp.width - 1 do
            local v = comp:getPixel(px, py)
            for oy = 0, s - 1 do
                for ox = 0, s - 1 do
                    big:putPixel(px * s + ox, py * s + oy, v)
                end
            end
        end
    end

    big:saveAs(args.output)
    return true
end

function analysis.compare_frames(args)
    local spr = assert(app.activeSprite, "No active sprite")
    cels.require_frame(spr, args.frame_a)
    cels.require_frame(spr, args.frame_b)
    local img_a = composite.frame(spr, args.frame_a)
    local img_b = composite.frame(spr, args.frame_b)

    local changed = 0
    local min_x, min_y = math.huge, math.huge
    local max_x, max_y = -1, -1
    for py = 0, img_a.height - 1 do
        for px = 0, img_a.width - 1 do
            local va = img_a:getPixel(px, py)
            local vb = img_b:getPixel(px, py)
            local aa = app.pixelColor.rgbaA(va)
            local ab = app.pixelColor.rgbaA(vb)
            local diff
            if aa == 0 and ab == 0 then
                diff = false
            else
                diff = va ~= vb
            end
            if diff then
                changed = changed + 1
                if px < min_x then min_x = px end
                if py < min_y then min_y = py end
                if px > max_x then max_x = px end
                if py > max_y then max_y = py end
            end
        end
    end

    local bounds
    if changed > 0 then
        bounds = {x = min_x, y = min_y, width = max_x - min_x + 1, height = max_y - min_y + 1}
    end
    return {changed_pixels = changed, total_pixels = img_a.width * img_a.height, changed_bounds = bounds}
end

function analysis.get_color_stats(args)
    local spr = assert(app.activeSprite, "No active sprite")
    cels.require_frame(spr, args.frame_index)
    local img = composite.frame(spr, args.frame_index)

    local counts = {}
    local opaque = 0
    for py = 0, img.height - 1 do
        for px = 0, img.width - 1 do
            local v = img:getPixel(px, py)
            if app.pixelColor.rgbaA(v) > 0 then
                opaque = opaque + 1
                local hex = string.format("#%02X%02X%02X",
                    app.pixelColor.rgbaR(v),
                    app.pixelColor.rgbaG(v),
                    app.pixelColor.rgbaB(v))
                counts[hex] = (counts[hex] or 0) + 1
            end
        end
    end

    local colors = {}
    for hex, count in pairs(counts) do
        colors[#colors + 1] = {color = hex, count = count}
    end
    table.sort(colors, function(a, b)
        if a.count == b.count then return a.color < b.color end
        return a.count > b.count
    end)
    local top = {}
    for index = 1, math.min(args.top, #colors) do
        top[index] = colors[index]
    end
    return {frame = args.frame_index, unique_colors = #colors, opaque_pixels = opaque, top_colors = top}
end

return analysis
