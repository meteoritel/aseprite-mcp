local composite = require("lua_runtime.composite")
local layers = require("lua_runtime.layers")
local project = require("lua_runtime.project")
local timeline = {}

local function record(transfers, filename, source, target, path, action, reason)
    transfers[#transfers + 1] = {
        source_filename = filename, source_frame = source, target_frame = target,
        layer_path = path, action = action, reason = reason,
    }
end

local function copy_cel(dst, layer, frame, cel)
    local copy = dst:newCel(layer, frame, cel.image:clone(), cel.position)
    copy.opacity = cel.opacity
    copy.zIndex = cel.zIndex
end

local function mapped_layer(src, dst, ref)
    local source = layers.find(src, ref)
    local target = layers.find(dst, ref)
    local path = type(ref) == "table" and ref or {ref}
    if target then path = layers.path(target) end
    if source and (source.isGroup or source.isTilemap) then error("Expected source image layer: " .. layers.ref_text(ref)) end
    if target and (target.isGroup or target.isTilemap) then error("Expected target image layer: " .. layers.ref_text(ref)) end
    local parent
    if not target and source and #path > 1 then
        parent = layers.require_group(dst, {table.unpack(path, 1, #path - 1)})
    end
    return {source=source, target=target, path=path, parent=parent}
end

local function transfer_cel(dst, entry, index, cel, policy, replace)
    local frame = dst.frames[index]
    local old = entry.target and entry.target:cel(frame)
    local missing = entry.source and "missing_cel" or "missing_layer"
    if not cel then
        if old and policy == "clear" then
            dst:deleteCel(old)
            return "cleared", missing
        end
        return "skipped", missing
    end
    if old and not replace then return "skipped", "occupied" end
    if not entry.target then
        entry.target = dst:newLayer()
        entry.target.name = entry.path[#entry.path]
        if entry.parent then entry.target.parent = entry.parent end
    end
    if old then dst:deleteCel(old) end
    copy_cel(dst, entry.target, frame, cel)
    return old and "replaced" or "created", "source_cel"
end

function timeline.copy_mapped_frames(args, output)
    local src = assert(app.activeSprite, "Missing source")
    local dst = assert(app.open(args.target), "Cannot open target")
    if src.colorMode ~= dst.colorMode then error("Source and target color modes differ") end
    local frames = args.frames or {}
    if not args.frames then
        for i = 1, #src.frames do frames[i] = i end
    end
    for _, index in ipairs(frames) do
        if index > #src.frames then error("Source frame out of range: " .. index) end
    end
    local last = args.start + #frames - 1
    if last > #dst.frames and not args.extend then error("Target timeline ends before frame " .. last) end

    local entries, paths, transfers = {}, {}, {}
    for _, ref in ipairs(args.layer_names) do
        local entry = mapped_layer(src, dst, ref)
        entry.policy = entry.source and args.missing_cel or args.missing_layer
        if entry.policy == "error" then
            if not entry.source then error("Missing source layer " .. layers.ref_text(ref)) end
            for _, index in ipairs(frames) do
                if not entry.source:cel(index) then error("Missing source cel " .. layers.ref_text(ref) .. " frame " .. index) end
            end
        end
        entries[#entries+1] = entry
    end
    app.transaction(function()
        while #dst.frames < last do dst:newEmptyFrame() end
        for _, entry in ipairs(entries) do
            for i, index in ipairs(frames) do
                local target = args.start + i - 1
                local cel = entry.source and entry.source:cel(index)
                local action, reason = transfer_cel(dst, entry, target, cel, entry.policy, args.replace)
                record(transfers, args.source, index, target, entry.path, action, reason)
                if action ~= "skipped" then project.record_target(paths, entry.path) end
            end
        end
    end)
    return project.save(dst, output, paths, transfers)
end

-- Each source constrains the relative order of siblings it actually contains.
local function collect(siblings, parent, filename)
    local previous
    local seen = {}
    for _, layer in ipairs(siblings) do
        local name = layer.name
        local label = filename .. " " .. layers.ref_text(layers.path(layer))
        if layer.isTilemap then error("Tilemap not supported: " .. label) end
        if seen[name] then error("Ambiguous layer: " .. label) end
        seen[name] = true
        local node = parent.children[name]
        if not node then
            node = {layer=layer, filename=filename, children={}, order={}, after={}, incoming=0}
            parent.children[name] = node
            parent.order[#parent.order+1] = node
        else
            local other = node.layer
            if other.isGroup ~= layer.isGroup or other.isVisible ~= layer.isVisible
                or other.opacity ~= layer.opacity or other.blendMode ~= layer.blendMode then
                error("Incompatible layer properties: " .. label .. " vs " .. node.filename)
            end
        end
        if previous and not previous.after[node] then
            previous.after[node] = true
            node.incoming = node.incoming + 1
        end
        if layer.isGroup then collect(layer.layers, node, filename) end
        previous = node
    end
end

local function build_tree(dst, parent, leaves)
    for _ = 1, #parent.order do
        local selected
        for _, node in ipairs(parent.order) do
            if node.incoming == 0 and not node.target then
                selected = node
                break
            end
        end
        if not selected then
            local cycle = {}
            for _, node in ipairs(parent.order) do
                if not node.target then cycle[#cycle+1] = node.filename .. " " .. layers.ref_text(layers.path(node.layer)) end
            end
            error("Conflicting layer order: " .. table.concat(cycle, ", "))
        end
        for successor in pairs(selected.after) do successor.incoming = successor.incoming - 1 end
        local src = selected.layer
        local target = src.isGroup and dst:newGroup() or dst:newLayer()
        selected.target = target
        if parent.target then target.parent = parent.target end
        target.stackIndex = #target.parent.layers
        target.name = src.name
        target.isVisible = src.isVisible
        if src.opacity ~= nil and src.opacity ~= target.opacity then target.opacity = src.opacity end
        if src.blendMode ~= nil and src.blendMode ~= target.blendMode then target.blendMode = src.blendMode end
        if src.isGroup then
            build_tree(dst, selected, leaves)
        else
            leaves[#leaves+1] = target
        end
    end
end

local function palette_for(sprite, index)
    local selected = sprite.palettes[1]
    for i = 2, #sprite.palettes do
        local palette = sprite.palettes[i]
        if palette.frameNumber <= index then selected = palette end
    end
    return selected
end

local function same_palette(first, other)
    if #first ~= #other then return false end
    for i = 0, #first - 1 do
        if first:getColor(i).rgbaPixel ~= other:getColor(i).rgbaPixel then return false end
    end
    return true
end

local function check_composite(source, dst, index)
    local expected = composite.frame(source.sprite, source.frame, nil)
    local actual = composite.frame(dst, index, nil)
    for pixel in expected:pixels() do
        local a = pixel()
        local b = actual:getPixel(pixel.x, pixel.y)
        if a ~= b and (app.pixelColor.rgbaA(a) > 0 or app.pixelColor.rgbaA(b) > 0) then
            error("Composite changed: " .. source.filename .. " at " .. pixel.x .. "," .. pixel.y)
        end
    end
end

function timeline.merge_sprites_as_frames(args, output)
    local root = {children={}, order={}}
    local sources, opened = {}, {}
    local first, palette
    for i, item in ipairs(args.sources) do
        local filename = item.filename
        local src = opened[filename] or assert(app.open(filename), "Could not open " .. filename)
        opened[filename] = src
        if src.colorMode ~= ColorMode.RGB then error("Expected RGB: " .. filename) end
        if not item.frame_index and #src.frames ~= 1 then error("Specify frame_index for " .. filename) end
        local frame = item.frame_index or 1
        if frame > #src.frames then error("Frame out of range: " .. filename .. " frame " .. frame) end
        first = first or src
        if first.width ~= src.width or first.height ~= src.height then
            error(filename .. ": expected " .. first.width .. "x" .. first.height .. ", got " .. src.width .. "x" .. src.height)
        end
        local current = palette_for(src, frame)
        palette = palette or current
        if args.palette == "strict" and not same_palette(palette, current) then error("Palette differs: " .. filename) end
        collect(src.layers, root, filename)
        sources[i] = {sprite=src, filename=filename, frame=frame}
    end

    local dst = Sprite(first.width, first.height, ColorMode.RGB)
    local default = dst.layers[1]
    local leaves, paths, transfers = {}, {}, {}
    dst:setPalette(palette)
    build_tree(dst, root, leaves)
    dst:deleteLayer(default)
    for _, layer in ipairs(leaves) do paths[#paths+1] = layers.path(layer) end
    for i, source in ipairs(sources) do
        local frame = i == 1 and dst.frames[1] or dst:newEmptyFrame()
        frame.duration = source.sprite.frames[source.frame].duration
        for j, layer in ipairs(leaves) do
            local original = layers.find(source.sprite, paths[j])
            local cel = original and original:cel(source.frame)
            local reason = original and "missing_cel" or "missing_layer"
            if cel then
                copy_cel(dst, layer, frame, cel)
                reason = "source_cel"
            end
            record(transfers, source.filename, source.frame, i, paths[j], cel and "created" or "skipped", reason)
        end
    end
    if args.tag ~= "" then
        local tag = dst:newTag(1, #sources)
        tag.name = args.tag
        tag.aniDir = AniDir.FORWARD
    end
    for i, source in ipairs(sources) do check_composite(source, dst, i) end
    return project.save(dst, output, paths, transfers)
end

return timeline
