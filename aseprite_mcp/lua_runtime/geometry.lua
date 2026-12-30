local cel_edits = require("lua_runtime.cel_edit")
local slices = require("lua_runtime.slices")
local geometry = {}
local rgba = app.pixelColor

local function stroke_point(img, x, y, color, radius)
    for py = math.max(0, y - radius), math.min(img.height - 1, y + radius) do
        for px = math.max(0, x - radius), math.min(img.width - 1, x + radius) do
            img:putPixel(px, py, color)
        end
    end
end

local function stroke_line(img, start, finish, color, radius)
    local dx, dy = math.abs(finish.x - start.x), math.abs(finish.y - start.y)
    if dx == 0 and dy == 0 then
        stroke_point(img, start.x, start.y, color, radius)
        return
    end
    local sx, sy = finish.x >= start.x and 1 or -1, finish.y >= start.y and 1 or -1
    local horizontal = dx >= dy
    local axis = horizontal and start.x or start.y
    local limit = horizontal and img.width or img.height
    local direction = horizontal and sx or sy
    local major, minor = math.max(dx, dy), math.min(dx, dy)
    local lower, upper = -radius, limit + radius - 1
    if direction < 0 then lower, upper = upper, lower end
    local first_step = math.max(0, direction * (lower - axis))
    local last_step = math.min(major, direction * (upper - axis))
    for step = first_step, last_step do
        local offset = math.floor((step * (minor + 0.0)) / major + 0.5)
        local x = start.x + sx * (horizontal and step or offset)
        local y = start.y + sy * (horizontal and offset or step)
        stroke_point(img, x, y, color, radius)
    end
end

local function fill_polygon(img, points, color)
    local top, bottom = points[1].y, points[1].y
    for _, point in ipairs(points) do
        top, bottom = math.min(top, point.y), math.max(bottom, point.y)
    end
    for y = math.max(0, top), math.min(img.height - 1, bottom) do
        local nodes = {}
        local previous = points[#points]
        for _, point in ipairs(points) do
            if (point.y < y) ~= (previous.y < y) then
                nodes[#nodes + 1] = point.x + (y - point.y) * (previous.x - point.x) / (previous.y - point.y)
            end
            previous = point
        end
        table.sort(nodes)
        for index = 1, #nodes - 1, 2 do
            local left = math.max(0, math.floor(nodes[index] + 0.5))
            local right = math.min(img.width - 1, math.floor(nodes[index + 1] + 0.5))
            for x = left, right do img:putPixel(x, y, color) end
        end
    end
end

local function apply_geometry(sprite, frame_index, operation, batch, rect, excluded)
    local state = batch:state(operation.layer_name, frame_index, operation.create_if_missing)
    local points = operation.points
    if rect then
        points = {}
        for index, point in ipairs(operation.points) do
            points[index] = { x = point.x + rect.x, y = point.y + rect.y }
        end
    end
    local surface = {
        width = sprite.width, height = sprite.height,
        putPixel = function(_, x, y, color)
            if not cel_edits.in_canvas(sprite, x, y) then return end
            if rect and not slices.contains_pixel(rect, x, y) then
                excluded[state.key .. ":" .. x .. ":" .. y] = true
                return
            end
            state:put(x, y, color)
        end,
    }
    local color = rgba.rgba(table.unpack(operation.color))
    local radius = 0
    if operation.kind == "path" then
        radius = math.max(0, math.floor(operation.thickness / 2))
    elseif operation.fill then
        fill_polygon(surface, points, color)
    end
    for index = 1, #points - 1 do
        stroke_line(surface, points[index], points[index + 1], color, radius)
    end
    if operation.kind == "polygon" then
        stroke_line(surface, points[#points], points[1], color, 0)
    end
end

function geometry.draw_geometry(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local batch = cel_edits.batch(sprite)
    local excluded = {}
    local rect = args.slice_name and slices.require_bounded(sprite, args.slice_name).bounds
    for index, operation in ipairs(args.operations) do
        local ok, message = pcall(apply_geometry, sprite, args.frame_index, operation, batch, rect, excluded)
        if not ok then error("operations[" .. (index - 1) .. "]: " .. message, 0) end
    end
    local count = 0
    for _ in pairs(excluded) do count = count + 1 end
    return batch:save(output, count)
end

return geometry
