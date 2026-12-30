local cel_edits = require("lua_runtime.cel_edit")
local drawing = {}

local function draw_on_canvas_cel(args, output, paint)
    local batch = cel_edits.batch(assert(app.activeSprite, "No active sprite"))
    local state = batch:state(args.layer_name, args.frame_index, args.create_if_missing)
    paint(state)
    return batch:save(output)
end

function drawing.draw_pixels_at(args, output)
    return draw_on_canvas_cel(args, output, function(state)
        for _, pixel in ipairs(args.pixels) do
            state:put(pixel.x, pixel.y, app.pixelColor.rgba(table.unpack(pixel.rgba)))
        end
    end)
end

local function stroke(state, x, y, color, size)
    local radius = math.max(0, math.floor(size / 2))
    for dy = -radius, radius do
        for dx = -radius, radius do
            state:put(x + dx, y + dy, color)
        end
    end
end

function drawing.draw_line_at(args, output)
    return draw_on_canvas_cel(args, output, function(state)
        local x, y, end_x, end_y = args.x1, args.y1, args.x2, args.y2
        local color = app.pixelColor.rgba(table.unpack(args.rgba))
        local dx, dy = math.abs(end_x - x), -math.abs(end_y - y)
        local sx, sy = x < end_x and 1 or -1, y < end_y and 1 or -1
        local distance = dx + dy
        while true do
            stroke(state, x, y, color, args.thickness)
            if x == end_x and y == end_y then break end

            local next_distance = 2 * distance
            if next_distance >= dy then
                distance = distance + dy
                x = x + sx
            end
            if next_distance <= dx then
                distance = distance + dx
                y = y + sy
            end
        end
    end)
end

local function draw_with_tool(args, output, tool, points)
    return draw_on_canvas_cel(args, output, function(state)
        -- useTool writes to the active document and may trim its cel to visible bounds.
        local sprite = state.sprite
        local scratch = Sprite(sprite.width, sprite.height, sprite.colorMode)
        local ok, problem = pcall(function()
            app.activeSprite = scratch
            local layer = scratch.layers[1]
            app.activeLayer = layer
            app.activeFrame = scratch.frames[1]
            if state.image then
                local image = Image(sprite.width, sprite.height, sprite.colorMode)
                image:drawImage(state.image, state.origin)
                scratch:newCel(layer, 1, image)
            end
            app.useTool{tool = tool, color = Color(table.unpack(args.rgba)), points = points}
            local painted = cel_edits.batch(scratch):state(layer.name, 1, true)
            for y = 0, sprite.height - 1 do
                for x = 0, sprite.width - 1 do
                    state:put(x, y, painted:original(x, y))
                end
            end
        end)
        scratch:close()
        app.activeSprite = sprite
        if not ok then error(problem, 0) end
    end)
end

function drawing.draw_rectangle_at(args, output)
    local tool = args.fill and "filled_rectangle" or "rectangle"
    return draw_with_tool(args, output, tool, {
        Point(args.x, args.y), Point(args.x + args.width - 1, args.y + args.height - 1),
    })
end

function drawing.draw_ellipse_at(args, output)
    local tool = args.fill and "filled_ellipse" or "ellipse"
    return draw_with_tool(args, output, tool, {
        Point(args.center_x - args.radius_x, args.center_y - args.radius_y),
        Point(args.center_x + args.radius_x, args.center_y + args.radius_y),
    })
end

function drawing.fill_area_at(args, output)
    return draw_with_tool(args, output, "paint_bucket", {Point(args.x, args.y)})
end

local function interpolate_color(from, to, ratio)
    return math.floor(from + (to - from) * ratio + 0.5)
end

function drawing.apply_gradient_rect(args, output)
    return draw_on_canvas_cel(args, output, function(state)
        local image = state.sprite
        local start, finish = args.color_start, args.color_end
        local span = (args.horizontal and args.width or args.height) - 1
        local top = math.max(args.y, 0)
        local left = math.max(args.x, 0)
        local bottom = math.min(args.y + args.height - 1, image.height - 1)
        local right = math.min(args.x + args.width - 1, image.width - 1)
        for y = top, bottom do
            for x = left, right do
                local offset = args.horizontal and (x - args.x) or (y - args.y)
                local ratio = span > 0 and offset / span or 0
                state:put(x, y, app.pixelColor.rgba(
                    interpolate_color(start[1], finish[1], ratio),
                    interpolate_color(start[2], finish[2], ratio),
                    interpolate_color(start[3], finish[3], ratio),
                    interpolate_color(start[4], finish[4], ratio)
                ))
            end
        end
    end)
end

return drawing
