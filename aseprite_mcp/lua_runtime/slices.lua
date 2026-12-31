local project = require("lua_runtime.project")
local layers = require("lua_runtime.layers")
local composite = require("lua_runtime.composite")
local slices = {}

function slices.find(sprite, name, require_unique)
    local found
    for _, slice in ipairs(sprite.slices) do
        if slice.name == name then
            if not require_unique then return slice end
            if found then error("Ambiguous slice name: " .. name) end
            found = slice
        end
    end
    return found
end

function slices.contains_pixel(bounds, x, y)
    return x >= bounds.x and x < bounds.x + bounds.width
        and y >= bounds.y and y < bounds.y + bounds.height
end

function slices.inside_canvas(sprite, bounds)
    return bounds and bounds.x >= 0 and bounds.y >= 0 and bounds.width >= 1 and bounds.height >= 1
        and bounds.x + bounds.width <= sprite.width and bounds.y + bounds.height <= sprite.height
end

local function describe(slice)
    local bounds, center, pivot = slice.bounds, slice.center, slice.pivot
    return {
        name = slice.name, x = bounds.x, y = bounds.y, width = bounds.width, height = bounds.height,
        center = center and {x = center.x, y = center.y, width = center.width, height = center.height},
        pivot = pivot and {x = pivot.x, y = pivot.y},
    }
end

function slices.require_bounded(sprite, name)
    local slice = assert(slices.find(sprite, name, true), "Slice not found: " .. name)
    if not slices.inside_canvas(sprite, slice.bounds) then error("Slice outside the canvas: " .. name) end
    return slice
end

function slices.snapshot(sprite, names)
    local selected = {}
    for index, name in ipairs(names) do
        selected[index] = describe(slices.require_bounded(sprite, name))
    end
    return selected
end

function slices.crop_boxes(sprite, names)
    local boxes = {}
    for index, name in ipairs(names) do
        local bounds = slices.require_bounded(sprite, name).bounds
        boxes[index] = {bounds.x, bounds.y, bounds.x + bounds.width, bounds.y + bounds.height}
    end
    return boxes
end

local function require_slice(sprite, name)
    return assert(slices.find(sprite, name, false),
        "Slice not found; use call_tool for list_slices to check names or create_slice to define a new slice")
end

function slices.create_slice(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    if slices.find(sprite, args.name, false) then error("Slice with that name already exists") end
    app.transaction(function()
        local slice = sprite:newSlice(Rectangle(args.x, args.y, args.width, args.height))
        slice.name = args.name
    end)
    return project.save(sprite, output, {})
end

function slices.create_group_slices(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    if #sprite.frames ~= 1 then error("Group slices require a single-frame project") end
    local container = layers.require_group(sprite, args.container_group)
    local names, planned = {}, {}
    for index, target in ipairs(args.targets) do
        local target_path = layers.path(container)
        target_path[#target_path + 1] = target.layer_name
        if names[target.slice_name] or slices.find(sprite, target.slice_name, false) then
            error("Slice " .. target.slice_name .. " already exists for " .. layers.ref_text(target_path))
        end
        names[target.slice_name] = true
        local _, bounds = composite.group_item(sprite, container, target.layer_name)
        planned[index] = {name = target.slice_name, bounds = bounds}
    end
    local created = {}
    app.transaction(function()
        for index, target in ipairs(planned) do
            local slice = sprite:newSlice(target.bounds)
            slice.name = target.name
            created[index] = describe(slice)
        end
    end)
    return project.save(sprite, output, {}, created)
end

function slices.set_slice_center(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local slice = require_slice(sprite, args.name)
    app.transaction(function()
        slice.center = Rectangle(args.x, args.y, args.width, args.height)
    end)
    return project.save(sprite, output, {})
end

function slices.set_slice_pivot(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local slice = require_slice(sprite, args.name)
    app.transaction(function()
        slice.pivot = Point(args.x, args.y)
    end)
    return project.save(sprite, output, {})
end

function slices.list_slices()
    local sprite = assert(app.activeSprite, "No active sprite")
    local listed = {}
    for index, slice in ipairs(sprite.slices) do
        listed[index] = describe(slice)
    end
    return listed
end

function slices.delete_slice(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local slice = require_slice(sprite, args.name)
    app.transaction(function()
        sprite:deleteSlice(slice)
    end)
    return project.save(sprite, output, {})
end

return slices
