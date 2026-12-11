local project = require("lua_runtime.project")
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

function slices.inside_canvas(sprite, bounds)
    return bounds and bounds.x >= 0 and bounds.y >= 0 and bounds.width >= 1 and bounds.height >= 1
        and bounds.x + bounds.width <= sprite.width and bounds.y + bounds.height <= sprite.height
end

function slices.crop_boxes(sprite, names)
    local boxes = {}
    for index, name in ipairs(names) do
        local slice = assert(slices.find(sprite, name, true), "Slice not found: " .. name)
        local bounds = slice.bounds
        if not slices.inside_canvas(sprite, bounds) then error("Slice outside the canvas: " .. name) end
        boxes[index] = {bounds.x, bounds.y, bounds.x + bounds.width, bounds.y + bounds.height}
    end
    return boxes
end

local function require_slice(sprite, name)
    return assert(slices.find(sprite, name, false),
        "Slice not found; call create_slice (step 2) first or check list_slices (step 3)")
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
        local bounds, center, pivot = slice.bounds, slice.center, slice.pivot
        listed[index] = {
            name = slice.name, x = bounds.x, y = bounds.y, width = bounds.width, height = bounds.height,
            center = center and {x = center.x, y = center.y, width = center.width, height = center.height},
            pivot = pivot and {x = pivot.x, y = pivot.y},
        }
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
