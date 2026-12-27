local cels = require("lua_runtime.cels")
local composite = require("lua_runtime.composite")
local layers = require("lua_runtime.layers")
local project = require("lua_runtime.project")
local slices = require("lua_runtime.slices")
local delivery = {}
local rgba = app.pixelColor

local function visible_equal(first, second)
    local first_alpha, second_alpha = rgba.rgbaA(first), rgba.rgbaA(second)
    if first_alpha == 0 or second_alpha == 0 then return first_alpha == second_alpha end
    return first == second
end

function delivery.copy_sprite(_, output)
    return project.save(assert(app.activeSprite, "No active sprite"), output, {})
end

local function copy_palette(source, target)
    local src_palette = source.palettes[1]
    if not src_palette or #src_palette == 0 then return false end
    local dst_palette = Palette(#src_palette)
    for index = 0, #src_palette - 1 do
        dst_palette:setColor(index, src_palette:getColor(index))
    end
    target:setPalette(dst_palette)
    return true
end

local function copy_clipped_cel(src_cel, slice_bounds, dst_sprite, dst_layer)
    local sx, sy = src_cel.position.x, src_cel.position.y
    local src_img = src_cel.image
    local left = math.max(sx, slice_bounds.x)
    local top = math.max(sy, slice_bounds.y)
    local right = math.min(sx + src_img.width, slice_bounds.x + slice_bounds.width)
    local bottom = math.min(sy + src_img.height, slice_bounds.y + slice_bounds.height)
    if right <= left or bottom <= top then return end

    local width, height = right - left, bottom - top
    local cropped = Image(width, height, ColorMode.RGB)
    local ox, oy = left - sx, top - sy
    for y = 0, height - 1 do
        for x = 0, width - 1 do
            cropped:putPixel(x, y, src_img:getPixel(ox + x, oy + y))
        end
    end
    local dst_cel = dst_sprite:newCel(dst_layer, dst_sprite.frames[1], cropped, Point(left - slice_bounds.x, top - slice_bounds.y))
    dst_cel.opacity = src_cel.opacity
end

function delivery.export_slice_project(args, output)
    local source = assert(app.activeSprite, "No active sprite")
    if #source.frames ~= 1 then error("Slice project export requires a single-frame project") end
    if source.colorMode ~= ColorMode.RGB then error("Slice project export requires an RGB project") end

    local slice = slices.require_bounded(source, args.slice_name)
    local bounds = slice.bounds
    local group = layers.require_group(source, args.layer_group)
    local group_path = layers.path(group)
    if #group.layers == 0 then
        error("Layer group is empty: " .. layers.ref_text(group_path))
    end
    local non_default_opacity = group.opacity ~= nil and group.opacity ~= 255
    local non_default_blend = group.blendMode ~= nil and group.blendMode ~= BlendMode.NORMAL
    if not args.preserve_group_root and (not group.isVisible or non_default_opacity or non_default_blend) then
        error("Root group '" .. layers.ref_text(group_path)
            .. "' has non-default visibility, opacity, or blend mode; pass preserve_group_root=true to keep it losslessly")
    end

    local renames = args.layer_rename or {}
    local matched_renames = {}
    local available_keys = {}
    local function inspect_children(siblings, prefix)
        local seen_names = {}
        for _, layer in ipairs(siblings) do
            if layer.isTilemap then
                error("Slice project export requires image layers or groups: " .. layers.ref_text(layers.path(layer)))
            end
            local rel_key = prefix and (prefix .. "/" .. layer.name) or layer.name
            available_keys[#available_keys + 1] = rel_key
            local renamed = renames[rel_key]
            local final_name = layer.name
            if renamed ~= nil then
                if not renamed:match("%S") then
                    error("Renamed layer name cannot be blank for '" .. rel_key .. "'")
                end
                matched_renames[rel_key] = renamed
                final_name = renamed
            end
            if seen_names[final_name] then
                error("Duplicate sibling layer name '" .. final_name .. "' after applying layer_rename")
            end
            seen_names[final_name] = true
            if layer.isGroup then
                inspect_children(layer.layers, rel_key)
            end
        end
    end
    inspect_children(group.layers, nil)

    for rel_key in pairs(renames) do
        if matched_renames[rel_key] == nil then
            error("layer_rename key '" .. rel_key .. "' not found inside group " .. layers.ref_text(group_path)
                .. ". Available keys: [" .. table.concat(available_keys, ", ") .. "]")
        end
    end

    local target = Sprite(bounds.width, bounds.height, ColorMode.RGB)
    local default_layer = target.layers[1]
    local palette_copied = false
    if args.copy_palette ~= false then
        palette_copied = copy_palette(source, target)
    end

    local exported_paths = {}
    local function copy_node(src_layer, dst_parent, rel_key)
        local dst_layer = src_layer.isGroup and target:newGroup() or target:newLayer()
        dst_layer.name = (rel_key and matched_renames[rel_key]) or src_layer.name
        dst_layer.isVisible = src_layer.isVisible
        if not src_layer.isGroup then
            dst_layer.opacity = src_layer.opacity
            dst_layer.blendMode = src_layer.blendMode
        end
        if dst_parent then dst_layer.parent = dst_parent end

        if src_layer.isGroup then
            for _, child in ipairs(src_layer.layers) do
                local child_key = rel_key and (rel_key .. "/" .. child.name) or child.name
                copy_node(child, dst_layer, child_key)
            end
        else
            local src_cel = src_layer:cel(source.frames[1])
            if src_cel then
                copy_clipped_cel(src_cel, bounds, target, dst_layer)
            end
            exported_paths[#exported_paths + 1] = layers.path(dst_layer)
        end
    end

    if args.preserve_group_root then
        copy_node(group, nil, nil)
    else
        for _, child in ipairs(group.layers) do
            copy_node(child, nil, child.name)
        end
    end
    target:deleteLayer(default_layer)

    local verified = false
    if args.verify_composite ~= false then
        local src_comp = composite.frame(source, 1, group_path)
        local dst_comp = composite.frame(target, 1, nil)
        for y = 0, bounds.height - 1 do
            for x = 0, bounds.width - 1 do
                local expected = src_comp:getPixel(bounds.x + x, bounds.y + y)
                local actual = dst_comp:getPixel(x, y)
                if not visible_equal(expected, actual) then
                    target:close()
                    app.activeSprite = source
                    error("Extracted slice composite mismatch at local (" .. x .. "," .. y .. "); target was not saved")
                end
            end
        end
        verified = true
    end

    local data = {
        slice_name = slice.name,
        source_bounds = {x = bounds.x, y = bounds.y, width = bounds.width, height = bounds.height},
        width = bounds.width,
        height = bounds.height,
        palette_copied = palette_copied,
        verified_composite = verified,
        renamed_layers = next(matched_renames) ~= nil and matched_renames or nil,
    }
    local saved = project.save(target, output, exported_paths, data)
    target:close()
    app.activeSprite = source
    return saved
end

local function match_layout(sprite, layout)
    local size = sprite.width // layout.columns
    if size * layout.columns ~= sprite.width or size * layout.rows ~= sprite.height then
        return nil, string.format("%s requires %dN x %dN", layout.name, layout.columns, layout.rows)
    end
    local slots = {}
    for name, origin in pairs(layout.origins) do
        local slice = slices.find(sprite, name, true)
        local group = layers.find(sprite, {name})
        if not slice or not group or not group.isGroup then
            return nil, layout.name .. " requires one slice and one top-level group named " .. name
        end
        local rect = slice.bounds
        if rect.x ~= origin[1]*size or rect.y ~= origin[2]*size or rect.width ~= size or rect.height ~= size then
            return nil, layout.name .. " has incorrect bounds for slot " .. name
        end
        slots[name] = {rect=rect, group=group}
    end
    return {name=layout.name, size=size, slots=slots}
end

local function inspect_spill(layer, slot, rect, findings)
    if not layer.isVisible then return end
    if layer.isGroup then
        for _, child in ipairs(layer.layers) do inspect_spill(child, slot, rect, findings) end
        return
    end
    if layer.isTilemap then error("Tilemap in block slot " .. slot) end
    local cel = layer:cel(1)
    if not cel or cel.opacity == 0 or layer.opacity == 0 then return end
    local samples, local_points = {}, {}
    for pixel in cel.image:pixels() do
        local x, y = pixel.x + cel.position.x, pixel.y + cel.position.y
        if not slices.contains_pixel(rect, x, y) and rgba.rgbaA(pixel()) ~= 0 then
            samples[#samples+1] = {x, y}
            local_points[#local_points+1] = {x - rect.x, y - rect.y}
            if #samples == 12 then break end
        end
    end
    if #samples > 0 then
        findings[#findings+1] = {
            level="warning", code="slot_overflow", slot=slot, layer_path=layers.path(layer),
            message="Visible pixels outside the slot were excluded", samples=samples, local_samples=local_points,
        }
    end
end

function delivery.block_snapshot(args)
    local sprite = assert(app.activeSprite, "Missing source")
    if sprite.colorMode ~= ColorMode.RGB or #sprite.frames ~= 1 then error("Expected a single-frame RGB block") end
    local selected, errors = nil, {}
    for _, layout in ipairs(args.layouts) do
        local match, reason = match_layout(sprite, layout)
        if match then
            if selected then error("Ambiguous block layout. Specify template.") end
            selected = match
        else
            errors[#errors+1] = reason
        end
    end
    if not selected then error("No matching block template. " .. table.concat(errors, " / ")) end
    if selected.size * selected.size > args.max_pixels then error("Block slot exceeds pixel budget") end

    local findings = {}
    for slot, entry in pairs(selected.slots) do
        inspect_spill(entry.group, slot, entry.rect, findings)
        local image = composite.frame(sprite, 1, {slot})
        Image(image, entry.rect):saveAs(app.fs.joinPath(args.directory, slot .. ".png"))
    end
    return {template=selected.name, size=selected.size, diagnostics=findings}
end

local function selected_frames(sprite, tag_name)
    local first, last = 1, #sprite.frames
    if tag_name ~= "" then
        local tag
        for _, candidate in ipairs(sprite.tags) do
            if candidate.name == tag_name then
                tag = candidate
                break
            end
        end
        if not tag then error("Tag not found: " .. tag_name) end
        first, last = tag.fromFrame.frameNumber, tag.toFrame.frameNumber
    end
    local frames = {}
    for i = first, last do frames[#frames+1] = i end
    return frames
end

function delivery.snapshot_frames(args)
    local sprite = assert(app.activeSprite, "Missing source")
    if args.square_max_pixels then
        if sprite.width ~= sprite.height then error("Plant textures require a square canvas") end
        if sprite.width * sprite.height > args.square_max_pixels then error("Plant texture exceeds pixel budget") end
    end
    local frames = args.frames or selected_frames(sprite, args.tag)
    for _, frame in ipairs(frames) do
        if frame > #sprite.frames then error("Frame index " .. frame .. " out of range") end
    end
    local clone = composite.flatten_visible(sprite)
    for i, frame in ipairs(frames) do
        local image = composite.flattened_frame(clone, frame, sprite.bounds)
        image:saveAs(app.fs.joinPath(args.directory, i .. ".png"))
    end
    clone:close()
    return {size={sprite.width, sprite.height}, frames=frames}
end

local function snapshot_model_slots(sprite, args)
    local selected, canvas = {}, nil
    for index, slot in ipairs(args.slots) do
        local name = slot.slice_name or slot.name
        local bounds, sampled = sprite.bounds, nil
        local implicit_canvas = not slot.slice_name and (#args.slots == 1 or slot.group)
        local matched_slice = slices.find(sprite, name, true)
        if matched_slice then
            bounds = slices.require_bounded(sprite, name).bounds
            sampled = name
        elseif not implicit_canvas then
            if slot.optional then
                selected[index] = {name = slot.name, found = false}
                goto continue
            end
            bounds = slices.require_bounded(sprite, name).bounds
            sampled = name
        end
        if bounds.width * bounds.height > args.max_pixels then error("Slot exceeds pixel budget: " .. slot.name) end
        local image
        if slot.group then
            layers.require_group(sprite, {slot.group})
            image = composite.frame(sprite, 1, {slot.group})
        else
            canvas = canvas or composite.frame(sprite, 1, nil)
            image = canvas
        end
        Image(image, bounds):saveAs(app.fs.joinPath(args.directory, index .. ".png"))
        selected[index] = {
            name = slot.name, found = true, slice_name = sampled,
            region = {x = bounds.x, y = bounds.y, width = bounds.width, height = bounds.height},
        }
        ::continue::
    end
    return selected
end

function delivery.snapshot_slices(args)
    local sprite = assert(app.activeSprite, "No active sprite")
    if #sprite.frames ~= 1 then error("Slice texture export requires a single-frame project") end
    if args.slots then return snapshot_model_slots(sprite, args) end
    local selected = slices.snapshot(sprite, args.names)
    sprite:saveCopyAs(args.path)
    return {size = {sprite.width, sprite.height}, slices = selected}
end

function delivery.read_model_spec()
    local sprite = assert(app.activeSprite, "No active sprite")
    local props = sprite.properties("aseprite_mcp")
    local raw_spec = props and props.minecraft_model or nil
    if type(raw_spec) ~= "string" or raw_spec == "" then
        raw_spec = nil
    end
    local slice_list = {}
    for _, slice in ipairs(sprite.slices) do
        local bounds = slice.bounds
        if bounds then
            slice_list[#slice_list + 1] = {
                name = slice.name,
                x = bounds.x,
                y = bounds.y,
                width = bounds.width,
                height = bounds.height,
            }
        end
    end
    local top_layers = {}
    for index, layer in ipairs(sprite.layers) do
        top_layers[index] = {
            name = layer.name,
            is_group = layer.isGroup,
            is_image = layer.isImage,
        }
    end
    return {
        width = sprite.width,
        height = sprite.height,
        frames = #sprite.frames,
        color_mode = sprite.colorMode == ColorMode.RGB and "rgb" or "other",
        slices = slice_list,
        top_layers = top_layers,
        model_spec = raw_spec,
    }
end

function delivery.import_image_as_layer(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    if sprite.colorMode ~= ColorMode.RGB then
        error("Import requires an RGB project; call set_color_mode(mode='rgb') (step 2) first.")
    end
    local frame = cels.require_frame(sprite, args.frame_index)
    local target_layer = layers.find(sprite, args.layer_name)
    local new_layer_name
    if target_layer then
        if target_layer.isGroup or target_layer.isTilemap then
            error("Import requires a leaf image layer: " .. layers.ref_text(args.layer_name))
        end
    else
        new_layer_name = layers.creatable_name(args.layer_name)
        if not new_layer_name then
            error("Layer " .. layers.ref_text(args.layer_name)
                .. " not found; call add_group / add_layer (step 2) first before targeting nested paths")
        end
    end
    local target_path = target_layer and layers.path(target_layer) or {new_layer_name}
    local source = assert(Image {fromFile = args.image_path}, "Could not load prepared RGBA import image")
    local cel = target_layer and target_layer:cel(frame) or nil

    local left, top = math.max(0, args.x), math.max(0, args.y)
    local right = math.min(sprite.width, args.x + source.width)
    local bottom = math.min(sprite.height, args.y + source.height)
    local overlap
    if right > left and bottom > top then
        overlap = {x = left, y = top, width = right - left, height = bottom - top}
    end

    local work = Image(sprite.width, sprite.height, ColorMode.RGB)
    if cel then work:drawImage(cel.image, cel.position) end
    local before = {}
    if overlap then
        for y = top, bottom - 1 do
            local row = {}
            for x = left, right - 1 do row[#row + 1] = work:getPixel(x, y) end
            before[#before + 1] = row
        end
    end
    work:drawImage(source, Point(args.x, args.y))

    local source_visible, target_before, target_after, changed = 0, 0, 0, 0
    if overlap then
        for y = top, bottom - 1 do
            local row = before[y - top + 1]
            for x = left, right - 1 do
                local source_pixel = source:getPixel(x - args.x, y - args.y)
                local old_pixel = row[x - left + 1]
                local new_pixel = work:getPixel(x, y)
                local source_alpha = rgba.rgbaA(source_pixel)
                if source_alpha > 0 then source_visible = source_visible + 1 end
                if rgba.rgbaA(old_pixel) > 0 then target_before = target_before + 1 end
                if rgba.rgbaA(new_pixel) > 0 then target_after = target_after + 1 end
                if not visible_equal(old_pixel, new_pixel) then changed = changed + 1 end
                if source_alpha > 0 and rgba.rgbaA(new_pixel) == 0 then
                    error("Import validation failed: visible source pixels did not land in layer '"
                        .. layers.ref_text(target_path) .. "' frame " .. args.frame_index
                        .. " at (" .. left .. "," .. top .. "," .. (right - left) .. "," .. (bottom - top)
                        .. "); the project was not saved. Re-read this region with get_sprite_map before retrying.")
                end
                if source_alpha == 255 and not visible_equal(source_pixel, new_pixel) then
                    error("Import validation failed: opaque source colors changed in layer '"
                        .. layers.ref_text(target_path) .. "' frame " .. args.frame_index
                        .. " at (" .. left .. "," .. top .. "," .. (right - left) .. "," .. (bottom - top)
                        .. "); the project was not saved. Re-read this region with get_sprite_map before retrying.")
                end
            end
        end
    end

    local outcome
    if args.prepared_visible == 0 then
        if args.source_visible > 0 and #args.transforms > 0 then
            outcome = "cleared_by_preprocessing"
        else
            outcome = "no_visible_source"
        end
    elseif not overlap or source_visible == 0 then
        outcome = "outside_canvas"
    elseif changed > 0 then
        outcome = "imported"
    else
        outcome = "unchanged"
    end
    local clipped = args.x < 0 or args.y < 0 or args.x + source.width > sprite.width
        or args.y + source.height > sprite.height
    local data = {
        write_status = changed > 0 and "committed" or "unchanged",
        outcome = outcome,
        source = {format = args.source_format, mode = args.source_mode, bit_depth = args.source_bit_depth,
            width = args.source_width, height = args.source_height, visible_pixels = args.source_visible},
        prepared = {width = source.width, height = source.height, transforms = args.transforms,
            visible_pixels = args.prepared_visible},
        target = {
            mode = "rgb",
            layer_path = target_path,
            frame_index = args.frame_index,
            x = args.x,
            y = args.y,
            has_cel = changed > 0 or cel ~= nil,
        },
        overlap = overlap and {region = overlap, source_visible = source_visible,
            target_visible_before = target_before, target_visible_after = target_after} or nil,
        clipped = clipped,
    }
    if changed == 0 then
        return {changed = false, layer_paths = {}, data = data}
    end
    app.transaction(function()
        local layer = target_layer
        if not layer then
            layer = sprite:newLayer()
            layer.name = new_layer_name
        end
        if cel then
            cel.image = work
            cel.position = Point(0, 0)
        else
            sprite:newCel(layer, frame, work, Point(0, 0))
        end
    end)
    return project.save(sprite, output, {target_path}, data)
end

function delivery.export_group_sprites(args)
    local sprite = assert(app.activeSprite, "No active sprite")
    if #sprite.frames ~= 1 then error("Group sprite export requires a single-frame project") end
    local container = layers.require_group(sprite, args.container_group)
    local sizes = {}
    for index, target in ipairs(args.targets) do
        local image, bounds = composite.group_item(sprite, container, target.layer_name)
        local cropped = Image(bounds.width, bounds.height, ColorMode.RGB)
        cropped:drawImage(image, Point(-bounds.x, -bounds.y))
        cropped:saveAs(target.staged_png)
        sizes[index] = {bounds.width, bounds.height}
    end
    return sizes
end

local function animation_bounds(flattened, frame_indices)
    local union
    local sampled = {}
    for _, frame_index in ipairs(frame_indices) do
        if not sampled[frame_index] then
            sampled[frame_index] = true
            local image = composite.flattened_frame(flattened, frame_index, flattened.bounds)
            local bounds = composite.visible_bounds(image)
            if bounds then
                union = union and union:union(bounds) or bounds
            end
        end
    end
    return union
end

function delivery.export_animation_gifs(args)
    local source = assert(app.activeSprite, "No active sprite")
    local source_frames = source.frames
    local compositing_plans = {}
    local targets = {}
    for index, target in ipairs(args.targets) do
        local key = ""
        if target.group_path then
            local group = layers.require_existing(source, target.group_path)
            key = layers.ref_text(target.group_path)
            if not group.isGroup then error("Expected a layer group: " .. key) end
        end
        local plan = compositing_plans[key]
        if not plan then
            plan = {path = target.group_path, remaining = 0}
            compositing_plans[key] = plan
        end
        plan.remaining = plan.remaining + 1
        local bounds = target.slice_name and slices.require_bounded(source, target.slice_name).bounds
        targets[index] = {plan = plan, bounds = bounds, label = key, path = target.path, preview = target.preview}
    end

    local sizes = {}
    for _, target in ipairs(targets) do
        local plan = target.plan
        if not plan.flattened then
            plan.flattened = composite.flatten_visible(source, plan.path)
        end
        local bounds = target.bounds
        if not bounds then
            plan.visible_bounds = plan.visible_bounds or animation_bounds(plan.flattened, args.frames)
            bounds = assert(plan.visible_bounds, "No visible pixels in the selected frames for " .. target.label)
        end
        local preview = target.preview
        local preview_width, preview_height
        if preview then
            preview_width, preview_height = bounds.width * preview.scale, bounds.height * preview.scale
            if preview_width * preview_height > args.preview_max_pixels then
                error("GIF preview exceeds the image budget: " .. preview.path)
            end
        end
        local animation = Sprite(bounds.width, bounds.height, ColorMode.RGB)
        local layer = animation.layers[1]
        for ordinal, source_index in ipairs(args.frames) do
            local frame = ordinal == 1 and animation.frames[1] or animation:newEmptyFrame()
            frame.duration = source_frames[source_index].duration
            local image = composite.flattened_frame(plan.flattened, source_index, bounds)
            animation:newCel(layer, frame, image)
        end
        animation:saveCopyAs(target.path)
        sizes[#sizes + 1] = {bounds.width, bounds.height}
        if preview then
            animation:resize(preview_width, preview_height)
            animation:saveCopyAs(preview.path)
            sizes[#sizes + 1] = {preview_width, preview_height}
        end
        animation:close()
        plan.remaining = plan.remaining - 1
        if plan.remaining == 0 then plan.flattened:close() end
    end
    app.activeSprite = source
    return sizes
end

return delivery
