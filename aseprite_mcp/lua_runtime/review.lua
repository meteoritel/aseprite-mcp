local cels = require("lua_runtime.cels")
local composite = require("lua_runtime.composite")
local layers = require("lua_runtime.layers")
local pixels = require("lua_runtime.pixels")
local slices = require("lua_runtime.slices")
local review = {}

function review.sample(sprite, args)
    local frame = cels.require_frame(sprite, args.frame_index)
    local region = args.region or {x = 0, y = 0, width = sprite.width, height = sprite.height}
    local area = region.width * region.height
    if args.max_layer_pixels and area * (1 + #args.refs) > args.max_layer_pixels then
        return {
            budget_exceeded = {
                kind = #args.refs == 0 and "region_pixels" or "layer_pixels",
                region = region,
                layer_count = #args.refs,
                required_pixels = area * (1 + #args.refs),
                max_pixels = args.max_layer_pixels,
            },
        }
    end
    local selected, seen, raw_pixels = {}, {}, 0
    for index, ref in ipairs(args.refs) do
        local path, cel = pixels.find_region_cel(sprite, ref, frame)
        local encoded = json.encode(path)
        if seen[encoded] then error("Duplicate review layer: " .. encoded) end
        seen[encoded] = true
        selected[index] = {layer_name = path, has_cel = cel ~= nil}
        if cel then
            raw_pixels = raw_pixels + area
            if raw_pixels > args.max_raw_pixels then
                return {
                    budget_exceeded = {
                        kind = "raw_pixels",
                        region = region,
                        layer_count = #args.refs,
                        required_pixels = raw_pixels,
                        max_pixels = args.max_raw_pixels,
                    },
                }
            end
            local path = app.fs.joinPath(args.directory, "cel-" .. index .. ".rgba")
            pixels.write_region(cel.image, cel.position.x, cel.position.y, region, path)
        end
    end

    local image = composite.frame(sprite, args.frame_index)
    local cropped = Image(region.width, region.height, ColorMode.RGB)
    cropped:drawImage(image, Point(-region.x, -region.y))
    cropped:saveAs(app.fs.joinPath(args.directory, "composite.png"))
    return {region = region, layers = selected}
end

function review.sample_frame(args)
    local sprite = assert(app.activeSprite, "no active project; call create_canvas (step 1) first")
    return review.sample(sprite, args)
end

function review.sample_nine_slice(args)
    local sprite = assert(app.activeSprite, "no active project; call create_canvas (step 1) first")
    local frame = cels.require_frame(sprite, args.source_frame)
    local selected = slices.find(sprite, args.slice_name, true)
    if not selected then
        error("Slice '" .. args.slice_name .. "' not found; use call_tool for list_slices to check names or create_slice to define a new slice")
    end
    local bounds = selected.bounds
    if not slices.inside_canvas(sprite, bounds) then
        error("Slice '" .. args.slice_name .. "' bounds are outside the canvas")
    end
    local center = assert(selected.center, "Slice '" .. args.slice_name .. "' has no 9-patch center; use call_tool for set_slice_center first")
    local cropped = Image(bounds.width, bounds.height, ColorMode.RGB)
    if args.source_layer then
        local layer = layers.require_leaf(sprite, args.source_layer, false)
        if layer.isTilemap then error("Source layer must be an image layer") end
        local cel = layer:cel(frame)
        if cel then
            cropped:drawImage(cel.image, Point(cel.position.x - bounds.x, cel.position.y - bounds.y))
        end
    else
        cropped:drawImage(composite.frame(sprite, args.source_frame), Point(-bounds.x, -bounds.y))
    end
    cropped:saveAs(args.path)
    return {x = center.x, y = center.y, width = center.width, height = center.height}
end

function review.render_contact_frames(args)
    local opened = {}
    for _, entry in ipairs(args.targets) do
        local sprite = opened[entry.source]
        if not sprite then
            sprite = assert(app.open(entry.source), "Could not open sprite: " .. entry.source)
            opened[entry.source] = sprite
        end
        if entry.frame < 1 or entry.frame > #sprite.frames then
            error("Frame index " .. entry.frame .. " out of range for " .. entry.source
                .. " (sprite has " .. #sprite.frames .. " frames, 1-based)")
        end
        composite.frame(sprite, entry.frame):saveAs(entry.path)
    end
    return true
end

function review.render_contact_slices(args)
    local sprite = assert(app.activeSprite, "No active sprite")
    cels.require_frame(sprite, args.frame_index)
    local boxes = slices.crop_boxes(sprite, args.names)
    composite.frame(sprite, args.frame_index):saveAs(args.path)
    return boxes
end

return review
