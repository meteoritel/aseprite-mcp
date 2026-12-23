local cels = require("lua_runtime.cels")
local layers = require("lua_runtime.layers")
local project = require("lua_runtime.project")
local slices = require("lua_runtime.slices")
local geometry = {}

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

    -- Start at the visible Bresenham step without changing its rounding phase.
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
            for x = left, right do
                img:putPixel(x, y, color)
            end
        end
    end
end

local function apply_geometry(spr, frame, operation, targets, rect, excluded)
    local target = layers.require_leaf(spr, operation.layer_name, operation.create_if_missing)
    project.record_target(targets, layers.path(target))
    if target.isTilemap then error("Geometry requires an image layer") end
    app.activeLayer = target
    app.activeFrame = frame
    local cel = cels.require_cel(spr, target, frame, operation.create_if_missing)
    local img = cels.normalize(spr, cel)
    local points = operation.points
    if rect then
        points = {}
        for index, point in ipairs(operation.points) do
            points[index] = {x=point.x + rect.x, y=point.y + rect.y}
        end
        local canvas = img
        img = {width=canvas.width, height=canvas.height}
        function img:putPixel(x, y, color)
            if slices.contains_pixel(rect, x, y) then
                canvas:putPixel(x, y, color)
            else
                excluded[target.id .. ":" .. x .. ":" .. y] = true
            end
        end
    end
    local color = Color(table.unpack(operation.color))
    local radius = 0
    if operation.kind == "path" then
        radius = math.max(0, math.floor(operation.thickness / 2))
    elseif operation.fill then
        fill_polygon(img, points, color)
    end
    for index = 1, #points - 1 do
        stroke_line(img, points[index], points[index + 1], color, radius)
    end
    if operation.kind == "polygon" then
        stroke_line(img, points[#points], points[1], color, 0)
    end
end

function geometry.draw_geometry(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local frame = cels.require_frame(sprite, args.frame_index)
    local targets, excluded = {}, {}
    local rect = args.slice_name and slices.require_bounded(sprite, args.slice_name).bounds
    app.transaction(function()
        for index, operation in ipairs(args.operations) do
            local ok, message = pcall(apply_geometry, sprite, frame, operation, targets, rect, excluded)
            if not ok then
                error("operations[" .. (index - 1) .. "]: " .. message, 0)
            end
        end
    end)
    local count = 0
    for _ in pairs(excluded) do count = count + 1 end
    return project.save(sprite, output, targets, count)
end

return geometry
