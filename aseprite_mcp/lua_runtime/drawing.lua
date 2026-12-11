local layers = require("lua_runtime.layers")
local cels = require("lua_runtime.cels")
local project = require("lua_runtime.project")
local drawing = {}

local function draw_on_canvas_cel(args, output, paint)
    local sprite = assert(app.activeSprite, "No active sprite")
    local frame = cels.require_frame(sprite, args.frame_index)
    local target
    app.transaction(function()
        target = layers.require_leaf(sprite, args.layer_name, args.create_if_missing)
        app.activeLayer = target
        app.activeFrame = frame
        local cel = cels.require_cel(sprite, target, frame, args.create_if_missing)
        paint(cels.normalize(sprite, cel))
    end)
    return project.save(sprite, output, {layers.path(target)})
end

function drawing.draw_pixels_at(args, output)
    return draw_on_canvas_cel(args, output, function(image)
        for _, pixel in ipairs(args.pixels) do
            image:putPixel(pixel.x, pixel.y, Color(table.unpack(pixel.rgba)))
        end
    end)
end

local function stroke(image, x, y, color, size)
    local radius = math.max(0, math.floor(size / 2))
    for dy = -radius, radius do
        for dx = -radius, radius do
            image:putPixel(x + dx, y + dy, color)
        end
    end
end

function drawing.draw_line_at(args, output)
    return draw_on_canvas_cel(args, output, function(image)
        local x, y, end_x, end_y = args.x1, args.y1, args.x2, args.y2
        local color = Color(table.unpack(args.rgba))
        local dx, dy = math.abs(end_x - x), -math.abs(end_y - y)
        local sx, sy = x < end_x and 1 or -1, y < end_y and 1 or -1
        local distance = dx + dy
        while true do
            stroke(image, x, y, color, args.thickness)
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
    return draw_on_canvas_cel(args, output, function()
        app.useTool({tool = tool, color = Color(table.unpack(args.rgba)), points = points})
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
    return draw_on_canvas_cel(args, output, function(image)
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
                image:putPixel(x, y, Color(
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
