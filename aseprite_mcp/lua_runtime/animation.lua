local cels = require("lua_runtime.cels")
local layers = require("lua_runtime.layers")
local project = require("lua_runtime.project")
local animation = {}

local function require_frame_range(sprite, first, last)
    if first < 1 or last > #sprite.frames or first > last then
        error("Frame range out of bounds (sprite has " .. #sprite.frames
            .. " frame(s), 1-based); call add_frames (step 2) first")
    end
end

local function create_cel_from_frame(sprite, layer, frame, source_index)
    local source = layer:cel(sprite.frames[source_index])
    if source then
        return sprite:newCel(layer, frame, source.image:clone(), source.position)
    end
    local image = Image(sprite.width, sprite.height, sprite.colorMode)
    return sprite:newCel(layer, frame, image, Point(0, 0))
end

local function ease(mode, t)
    if mode == "linear" then return t end
    if mode == "ease_in" then return t * t end
    if mode == "ease_out" then return 1 - (1 - t) * (1 - t) end
    if mode == "ease_in_out" then
        if t < 0.5 then return 2 * t * t end
        local u = -2 * t + 2
        return 1 - (u * u) / 2
    end
    return t * t * (3 - 2 * t)
end

local function leaf_layers(spr)
    local result = {}
    local function walk(layers)
        for _, layer in ipairs(layers) do
            if layer.isGroup then walk(layer.layers)
            else result[#result + 1] = layer end
        end
    end
    walk(spr.layers)
    return result
end

local function snapshot_cel(cel)
    if not cel then return nil end
    return {image=cel.image:clone(), position=Point(cel.position),
            opacity=cel.opacity, zIndex=cel.zIndex}
end

local function write_cel(spr, layer, frame, snapshot, replace)
    local existing = layer:cel(frame)
    if existing and not replace then return end
    if existing then spr:deleteCel(existing) end
    if snapshot then
        local cel = spr:newCel(layer, frame, snapshot.image:clone(), snapshot.position)
        cel.opacity = snapshot.opacity
        if snapshot.zIndex ~= nil then cel.zIndex = snapshot.zIndex end
    end
end

local function snapshot_frame(spr, frame)
    local result = {}
    for _, layer in ipairs(leaf_layers(spr)) do
        result[#result + 1] = {layer=layer, cel=snapshot_cel(layer:cel(frame))}
    end
    return result
end

local function write_frame(spr, frame, snapshot, replace)
    for _, entry in ipairs(snapshot) do
        write_cel(spr, entry.layer, frame, entry.cel, replace)
    end
end

function animation.add_frames(args, output)
    local spr = assert(app.activeSprite, "No active sprite")

    local first_added = #spr.frames + 1
    app.transaction(function()
        for _ = 1, args.count do
            local frame = spr:newFrame()
            if args.duration_ms then frame.duration = args.duration_ms / 1000 end
        end
    end)

    return project.save(spr, output, {}, first_added)
end

function animation.set_frame_duration_all(args, output)
    local spr = assert(app.activeSprite, "No active sprite")

    app.transaction(function()
        for i = 1, #spr.frames do
            spr.frames[i].duration = args.duration_ms / 1000.0
        end
    end)

    return project.save(spr, output, {})
end

function animation.set_frame_durations(args, output)
    local sprite = assert(app.activeSprite, "No active sprite")
    local selected = {}
    for _, entry in ipairs(args.frames) do
        local frame = cels.require_frame(sprite, entry.frame_index)
        if selected[entry.frame_index] then error("Duplicate frame index: " .. entry.frame_index) end
        selected[entry.frame_index] = {frame = frame, seconds = entry.duration_ms / 1000}
    end
    app.transaction(function()
        for _, edit in pairs(selected) do
            edit.frame.duration = edit.seconds
        end
    end)
    return project.save(sprite, output, {})
end

function animation.set_layer_visibility(args, output)
    local spr = assert(app.activeSprite, "No active sprite")

    local target = layers.require_existing(spr, args.layer_name)

    app.transaction(function()
        target.isVisible = args.visible
    end)

    return project.save(spr, output, {layers.path(target)})
end

function animation.set_layer_opacity(args, output)
    local spr = assert(app.activeSprite, "No active sprite")

    local target = layers.require_existing(spr, args.layer_name)

    app.transaction(function()
        target.opacity = args.opacity
    end)

    return project.save(spr, output, {layers.path(target)})
end

function animation.duplicate_frame_range(args, output)
    local spr = assert(app.activeSprite, "No active sprite")
    local first, last = args.start_frame, args.end_frame
    require_frame_range(spr, first, last)
    local snapshots = {}
    for fi = first, last do
        snapshots[#snapshots + 1] = {cels=snapshot_frame(spr, spr.frames[fi]), duration=spr.frames[fi].duration}
    end
    local first_added = #spr.frames + 1
    app.transaction(function()
        for repetition = 1, args.times do
            for _, snapshot in ipairs(snapshots) do
                local frame = spr:newFrame()
                frame.duration = snapshot.duration
                write_frame(spr, frame, snapshot.cels, true)
            end
        end
    end)
    return project.save(spr, output, {}, first_added)
end

function animation.set_cel_position(args, output)
    local spr = assert(app.activeSprite, "No active sprite")

    local source_index = args.source_frame_index
    if source_index ~= nil and (source_index < 1 or source_index > #spr.frames) then
        error("Source frame index out of range")
    end

    local target_layer = layers.require_existing(spr, args.layer_name)

    local frame = cels.require_frame(spr, args.frame_index)

    app.transaction(function()
        local cel = target_layer:cel(frame)
        if not cel and args.create_if_missing then
            local source_frame = args.source_frame_index or args.frame_index
            cel = create_cel_from_frame(spr, target_layer, frame, source_frame)
        end
        if not cel then error("No cel on the selected layer/frame; draw pixels (step 2) or set create_if_missing=true") end
        cel.position = Point(args.x, args.y)
    end)

    return project.save(spr, output, {layers.path(target_layer)})
end

function animation.tween_cel_positions(args, output)
    local spr = assert(app.activeSprite, "No active sprite")

    local source_index = args.source_frame_index
    if source_index ~= nil and (source_index < 1 or source_index > #spr.frames) then
        error("Source frame index out of range")
    end

    local target_layer = layers.require_existing(spr, args.layer_name)

    local start_idx = args.start_frame
    local end_idx = args.end_frame
    require_frame_range(spr, start_idx, end_idx)

    local span = end_idx - start_idx
    app.transaction(function()
        for fi = start_idx, end_idx do
            local t = 0
            if span > 0 then
                t = (fi - start_idx) / span
            end
            local x = math.floor(args.start_x + (args.end_x - args.start_x) * t + 0.5)
            local y = math.floor(args.start_y + (args.end_y - args.start_y) * t + 0.5)
            local frame = spr.frames[fi]
            local cel = target_layer:cel(frame)
            if not cel and args.create_missing_cels then
                local source_frame = args.source_frame_index or start_idx
                cel = create_cel_from_frame(spr, target_layer, frame, source_frame)
            end
            if cel then
                cel.position = Point(x, y)
            end
        end
    end)

    return project.save(spr, output, {layers.path(target_layer)})
end

function animation.offset_cel_positions(args, output)
    local spr = assert(app.activeSprite, "No active sprite")

    local start_idx = args.start_frame
    local end_idx = args.end_frame
    require_frame_range(spr, start_idx, end_idx)
    local frames = spr.frames
    local targets, paths, seen = {}, {}, {}
    for index, ref in ipairs(args.layer_names) do
        local layer = layers.require_existing(spr, ref)
        local path = layers.path(layer)
        local key = layers.ref_text(path)
        if seen[key] then error("Duplicate layer: " .. key) end
        seen[key] = true
        targets[index], paths[index] = layer, path
    end

    app.transaction(function()
        for _, layer in ipairs(targets) do
            for fi = start_idx, end_idx do
                local cel = layer:cel(frames[fi])
                if cel then
                    local pos = cel.position
                    cel.position = Point(pos.x + args.dx, pos.y + args.dy)
                end
            end
        end
    end)

    return project.save(spr, output, paths)
end

function animation.create_cel(args, output)
    local spr = assert(app.activeSprite, "No active sprite")

    local frame = cels.require_frame(spr, args.frame_index)

    local target = layers.require_existing(spr, args.layer_name)

    app.transaction(function()
        local cel = target:cel(frame)
        if cel then return end
        local img = Image(spr.width, spr.height, spr.colorMode)
        spr:newCel(target, frame, img, Point(args.x, args.y))
    end)

    return project.save(spr, output, {layers.path(target)})
end

function animation.clear_cel(args, output)
    local spr = assert(app.activeSprite, "No active sprite")

    local frame = cels.require_frame(spr, args.frame_index)

    local target = layers.require_existing(spr, args.layer_name)

    app.transaction(function()
        local cel = target:cel(frame)
        if cel then
            spr:deleteCel(cel)
        end
    end)

    return project.save(spr, output, {layers.path(target)})
end

function animation.copy_cel(args, output)
    local spr = assert(app.activeSprite, "No active sprite")
    local src, dst = args.source_frame, args.target_frame
    if src < 1 or src > #spr.frames then error("Source frame out of range") end
    if dst < 1 or (dst > #spr.frames and not args.create_target_frame) then error("Target frame out of range. Tip: call add_frames first or enable create_target_frame.") end
    local layer = layers.find(spr, args.layer_name)
    if not layer then error(("Layer '" .. layers.ref_text(args.layer_name) .. "' not found. Existing layers: [") .. layers.names(spr) .. "]. Tip: call add_layer first.") end
    if layer.isGroup then error("Select a leaf layer for cel copying") end
    local snapshot = snapshot_cel(layer:cel(spr.frames[src]))
    if not snapshot then error(("No source cel on layer '" .. layers.ref_text(args.layer_name) .. "' at frame " .. args.source_frame)) end
    if src == dst then return {changed = false, layer_paths = {}, data = 0} end
    local added = math.max(0, dst - #spr.frames)
    app.transaction(function()
        while #spr.frames < dst do spr:newFrame() end
        write_cel(spr, layer, spr.frames[dst], snapshot, args.replace)
    end)
    return project.save(spr, output, {layers.path(layer)}, added)
end

function animation.copy_frame(args, output)
    local spr = assert(app.activeSprite, "No active sprite")
    local src = args.source_frame
    local dst = args.target_frame
    if src < 1 or src > #spr.frames then error("Source frame out of range") end
    if dst ~= nil and (dst < 1 or dst > #spr.frames) then error("Target frame out of range") end
    if src == dst then return {changed = false, layer_paths = {}, data = dst} end
    local snapshot = snapshot_frame(spr, spr.frames[src])
    app.transaction(function()
        local frame
        if dst == nil then
            frame = spr:newFrame()
            frame.duration = spr.frames[src].duration
        else
            frame = spr.frames[dst]
        end
        write_frame(spr, frame, snapshot, args.overwrite or dst == nil)
        dst = frame.frameNumber
    end)
    return project.save(spr, output, {}, dst)
end

function animation.propagate_frame_to_range(args, output)
    local spr = assert(app.activeSprite, "No active sprite")
    local src, first, last = args.source_frame, args.start_frame, args.end_frame
    if src < 1 or src > #spr.frames then error("Source frame out of range") end
    require_frame_range(spr, first, last)
    if first == src and last == src then return {changed = false, layer_paths = {}} end
    local snapshot = snapshot_frame(spr, spr.frames[src])
    app.transaction(function()
        for fi = first, last do
            if fi ~= src then write_frame(spr, spr.frames[fi], snapshot, args.overwrite) end
        end
    end)
    return project.save(spr, output, {})
end

function animation.set_tag(args, output)
    local spr = assert(app.activeSprite, "No active sprite")

    local start_idx = args.from_frame
    local end_idx = args.to_frame
    require_frame_range(spr, start_idx, end_idx)

    local tag = nil
    for _, t in ipairs(spr.tags) do
        if t.name == (args.name) then tag = t break end
    end
    if not tag then
        tag = spr:newTag(start_idx, end_idx)
    else
        tag.fromFrame = spr.frames[start_idx]
        tag.toFrame = spr.frames[end_idx]
    end
    tag.name = (args.name)
    tag.aniDir = AniDir[args.direction]

    return project.save(spr, output, {})
end

function animation.propagate_cels(args, output)
    local spr = assert(app.activeSprite, "No active sprite")
    local src, first, last = args.source_frame, args.start_frame, args.end_frame
    if src < 1 or src > #spr.frames then error("Source frame out of range") end
    require_frame_range(spr, first, last)
    local snapshot, paths = {}, {}
    for _, name in ipairs(args.layer_names) do
        local layer = layers.find(spr, name)
        if not layer then error("Layer " .. layers.ref_text(name) .. " not found. Existing layers: [" .. layers.names(spr) .. "]") end
        if layer.isGroup then error("Select a leaf layer for cel propagation") end
        project.record_target(paths, layers.path(layer))
        snapshot[#snapshot + 1] = {layer=layer, cel=snapshot_cel(layer:cel(spr.frames[src]))}
    end
    if first == src and last == src then return {changed = false, layer_paths = {}} end
    app.transaction(function()
        for fi = first, last do
            if fi ~= src then
                for _, entry in ipairs(snapshot) do
                    if entry.cel then write_cel(spr, entry.layer, spr.frames[fi], entry.cel, args.replace) end
                end
            end
        end
    end)
    return project.save(spr, output, paths)
end

function animation.tween_cel_positions_eased(args, output)
    local spr = assert(app.activeSprite, "No active sprite")

    local target_layer = layers.require_existing(spr, args.layer_name)

    local start_idx = args.start_frame
    local end_idx = args.end_frame
    require_frame_range(spr, start_idx, end_idx)

    local span = end_idx - start_idx
    app.transaction(function()
        for fi = start_idx, end_idx do
            local t = 0
            if span > 0 then
                t = (fi - start_idx) / span
            end
            local e = ease(args.easing, t)
            local x = math.floor(args.start_x + (args.end_x - args.start_x) * e + 0.5)
            local y = math.floor(args.start_y + (args.end_y - args.start_y) * e + 0.5)
            local frame = spr.frames[fi]
            local cel = target_layer:cel(frame)
            if not cel and args.create_missing_cels then
                local source_frame = args.source_frame_index or start_idx
                cel = create_cel_from_frame(spr, target_layer, frame, source_frame)
            end
            if cel then
                cel.position = Point(x, y)
            end
        end
    end)

    return project.save(spr, output, {layers.path(target_layer)})
end

function animation.oscillate_cel_positions(args, output)
    local spr = assert(app.activeSprite, "No active sprite")

    local target_layer = layers.require_existing(spr, args.layer_name)

    local start_idx = args.start_frame
    local end_idx = args.end_frame
    require_frame_range(spr, start_idx, end_idx)

    local amplitude_x = args.amplitude_x
    local amplitude_y = args.amplitude_y
    local cycles = args.cycles
    local phase = (args.phase_deg) * math.pi / 180
    local span = end_idx - start_idx

    app.transaction(function()
        for fi = start_idx, end_idx do
            local t = 0
            if span > 0 then
                t = (fi - start_idx) / span
            end
            local angle = 2 * math.pi * cycles * t + phase
            local dx = math.floor(amplitude_x * math.sin(angle) + 0.5)
            local dy = math.floor(amplitude_y * math.cos(angle) + 0.5)

            local frame = spr.frames[fi]
            local cel = target_layer:cel(frame)
            if not cel and args.create_missing_cels then
                local source_frame = args.source_frame_index or start_idx
                cel = create_cel_from_frame(spr, target_layer, frame, source_frame)
            end
            if cel then
                local pos = cel.position
                cel.position = Point(pos.x + dx, pos.y + dy)
            end
        end
    end)

    return project.save(spr, output, {layers.path(target_layer)})
end

function animation.tween_cel_opacity_eased(args, output)
    local spr = assert(app.activeSprite, "No active sprite")

    local target_layer = layers.require_existing(spr, args.layer_name)

    local start_idx = args.start_frame
    local end_idx = args.end_frame
    require_frame_range(spr, start_idx, end_idx)

    local span = end_idx - start_idx
    app.transaction(function()
        for fi = start_idx, end_idx do
            local t = 0
            if span > 0 then
                t = (fi - start_idx) / span
            end
            local e = ease(args.easing, t)
            local op = math.floor(args.start_opacity + (args.end_opacity - args.start_opacity) * e + 0.5)
            if op < 0 then op = 0 end
            if op > 255 then op = 255 end
            local frame = spr.frames[fi]
            local cel = target_layer:cel(frame)
            if not cel and args.create_missing_cels then
                local source_frame = args.source_frame_index or start_idx
                cel = create_cel_from_frame(spr, target_layer, frame, source_frame)
            end
            if cel then
                cel.opacity = op
            end
        end
    end)

    return project.save(spr, output, {layers.path(target_layer)})
end

function animation.tween_cel_scale_eased(args, output)
    local spr = assert(app.activeSprite, "No active sprite")

    local target_layer = layers.require_existing(spr, args.layer_name)

    local start_idx = args.start_frame
    local end_idx = args.end_frame
    require_frame_range(spr, start_idx, end_idx)

    local source_frame = args.source_frame_index
    if source_frame == nil then
        source_frame = start_idx
    end
    if source_frame < 1 or source_frame > #spr.frames then
        error("Source frame out of range")
    end

    local source_cel = target_layer:cel(spr.frames[source_frame])
    if not source_cel then
        error("Source cel not found")
    end

    local base_img = source_cel.image:clone()
    local base_w = base_img.width
    local base_h = base_img.height
    local base_pos = source_cel.position

    local span = end_idx - start_idx
    app.transaction(function()
        for fi = start_idx, end_idx do
            local t = 0
            if span > 0 then
                t = (fi - start_idx) / span
            end
            local e = ease(args.easing, t)
            local scale = args.start_scale + (args.end_scale - args.start_scale) * e
            local new_w = math.max(1, math.floor(base_w * scale + 0.5))
            local new_h = math.max(1, math.floor(base_h * scale + 0.5))

            local dst_frame = spr.frames[fi]
            local dst_cel = target_layer:cel(dst_frame)
            if dst_cel and args.replace then
                spr:deleteCel(dst_cel)
                dst_cel = nil
            end
            if not dst_cel and args.create_missing_cels then
                local img = base_img:clone()
                img:resize(new_w, new_h)
                local pos_x = base_pos.x
                local pos_y = base_pos.y
                if (args.anchor) == "center" then
                    local cx = base_pos.x + base_w / 2
                    local cy = base_pos.y + base_h / 2
                    pos_x = math.floor(cx - new_w / 2 + 0.5)
                    pos_y = math.floor(cy - new_h / 2 + 0.5)
                end
                dst_cel = spr:newCel(target_layer, dst_frame, img, Point(pos_x, pos_y))
            end
        end
    end)

    return project.save(spr, output, {layers.path(target_layer)})
end

function animation.delete_frame(args, output)
    local spr = assert(app.activeSprite, "No active sprite")

    local frame = cels.require_frame(spr, args.frame_index)
    if #spr.frames <= 1 then error("Cannot delete the only frame") end

    app.transaction(function()
        spr:deleteFrame(frame)
    end)

    return project.save(spr, output, {})
end

function animation.delete_tag(args, output)
    local spr = assert(app.activeSprite, "No active sprite")

    local target = nil
    for _, tag in ipairs(spr.tags) do
        if tag.name == (args.name) then target = tag break end
    end
    if not target then error("Tag not found") end

    app.transaction(function()
        spr:deleteTag(target)
    end)

    return project.save(spr, output, {})
end

function animation.set_cel_opacity(args, output)
    local spr = assert(app.activeSprite, "No active sprite")

    local frame = cels.require_frame(spr, args.frame_index)

    local target = layers.find(spr, args.layer_name)
    if not target then error(("Layer '" .. layers.ref_text(args.layer_name) .. "' not found. Existing layers: [") .. layers.names(spr) .. "]. Tip: call add_layer first.") end

    local cel = target:cel(frame)
    if not cel then error("No cel at that layer/frame; draw pixels (step 2) or call create_cel first") end

    app.transaction(function()
        cel.opacity = args.opacity
    end)

    return project.save(spr, output, {layers.path(target)})
end

return animation
