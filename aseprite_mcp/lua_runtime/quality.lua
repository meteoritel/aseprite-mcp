local project = require("lua_runtime.project")
local layers = require("lua_runtime.layers")
local quality = {}

local function quality_layer(spr, ref)
    local layer = layers.find(spr, ref)
    if not layer then error("Requested layer " .. layers.ref_text(ref) .. " not found. Existing layers: [" .. layers.names(spr) .. "]") end
    if layer.isGroup then error("Select a leaf layer: " .. layers.ref_text(ref)) end
    return layer
end
local function select_layers(spr, refs)
    local result, seen = {}, {}
    local function append(layer)
        if not seen[layer.id] then table.insert(result, layer); seen[layer.id] = true end
    end
    local function walk(layers)
        for _, layer in ipairs(layers) do
            if layer.isGroup then walk(layer.layers) else append(layer) end
        end
    end
    if refs == nil then walk(spr.layers)
    else for _, ref in ipairs(refs) do append(quality_layer(spr, ref)) end end
    return result
end

local function prepare_audit(spr, opts)
    local first, last = opts.start_frame, opts.end_frame or #spr.frames
    if first < 1 or last > #spr.frames or last < first then error("Frame range out of bounds (1-based)") end
    local targets = select_layers(spr, opts.layer_names)
    local ranges, pairs = {}, {}
    for _, entry in ipairs(opts.ranges) do
        local layer = quality_layer(spr, entry.layer)
        if ranges[layer.id] then error("Repeated layer in layer_frame_ranges") end
        for _, span in ipairs(entry.ranges) do
            if span[2] > #spr.frames then error("Layer frame range exceeds sprite frames") end
        end
        ranges[layer.id] = entry.ranges
    end
    for _, pair in ipairs(opts.pairs) do
        table.insert(pairs, {quality_layer(spr, pair.a), quality_layer(spr, pair.b)})
    end
    local function in_ranges(layer, fi)
        if not ranges[layer.id] then return true end
        for _, span in ipairs(ranges[layer.id]) do
            if fi >= span[1] and fi <= span[2] then return true end
        end
        return false
    end
    local function bounds(cel)
        return {cel.position.x, cel.position.y, cel.image.width, cel.image.height}
    end
    local function overlaps_for_frame(fi, skip_full)
        local result = {}
        for _, pair in ipairs(pairs) do
            local a, b = pair[1]:cel(spr.frames[fi]), pair[2]:cel(spr.frames[fi])
            if a and b then
                local skip = skip_full and ((a.image.width == spr.width and a.image.height == spr.height)
                                        or (b.image.width == spr.width and b.image.height == spr.height))
                local ra, rb = bounds(a), bounds(b)
                if not skip and ra[1] < rb[1]+rb[3] and ra[1]+ra[3] > rb[1]
                            and ra[2] < rb[2]+rb[4] and ra[2]+ra[4] > rb[2] then
                    local entry = {frame=fi, a=layers.path(pair[1]), b=layers.path(pair[2])}
                    if opts.report_bounds then entry.a_bounds=ra; entry.b_bounds=rb end
                    table.insert(result, entry)
                end
            end
        end
        return result
    end
    return first, last, targets, in_ranges, overlaps_for_frame
end

function quality.ensure_layers_present(opts, output)
    local spr = assert(app.activeSprite, "No active sprite")
    local first, last = opts.start_frame, opts.end_frame or #spr.frames
    if first < 1 or last > #spr.frames or first > last then error("Frame range out of bounds (1-based)") end
    local targets = select_layers(spr, opts.layer_names)
    for _, layer in ipairs(targets) do
        if layer.isTilemap then error("ensure_layers_present requires image layers") end
    end
    app.transaction(function()
        for _, layer in ipairs(targets) do
            for fi = first, last do
                if not layer:cel(spr.frames[fi]) then
                    spr:newCel(layer, spr.frames[fi], Image(spr.width, spr.height, spr.colorMode), Point(0, 0))
                end
            end
        end
    end)
    local paths = {}
    for _, target in ipairs(targets) do
        project.record_target(paths, layers.path(target))
    end
    return project.save(spr, output, paths)
end

function quality.validate_scene(opts)
    local spr = assert(app.activeSprite, "No active sprite")
    local first, last = opts.start_frame, opts.end_frame or #spr.frames
    if first < 1 or last > #spr.frames or first > last then error("Frame range out of bounds (1-based)") end
    local result = {frames=#spr.frames, range={start=first, ["end"]=last}, missing_layers={}, missing_cels={}}
    for _, ref in ipairs(opts.required_layers) do
        local layer = layers.find(spr, ref)
        if not layer then table.insert(result.missing_layers, ref)
        elseif layer.isGroup then error("Select a leaf layer: " .. layers.ref_text(ref))
        else
            for fi = first, last do
                if not layer:cel(spr.frames[fi]) then
                    table.insert(result.missing_cels, {layer=layers.path(layer), frame=fi})
                end
            end
        end
    end
    return result
end

function quality.audit_animation(opts)
    local spr = assert(app.activeSprite, "No active sprite")
    local first, last, targets, in_ranges, overlaps_for_frame = prepare_audit(spr, opts)
    local result = {frames={start=first, ["end"]=last}, overlaps={}, out_of_range={}, cels={}}
    local total, overlaps_total, out_of_range_total = 0, 0, 0
    for fi = first, last do
        local entries = {}
        for _, layer in ipairs(targets) do
            local cel = layer:cel(spr.frames[fi])
            if cel then
                total = total + 1
                local entry = {layer=layers.path(layer)}
                if opts.report_bounds then
                    entry.x=cel.position.x; entry.y=cel.position.y; entry.w=cel.image.width; entry.h=cel.image.height
                end
                table.insert(entries, entry)
                if not in_ranges(layer, fi) then
                    out_of_range_total = out_of_range_total + 1
                    if #result.out_of_range < opts.max_out_of_range then
                        table.insert(result.out_of_range, {frame=fi, layer=layers.path(layer)})
                    end
                end
            end
        end
        if opts.report_cels then table.insert(result.cels, {frame=fi, cels=entries}) end
        for _, entry in ipairs(overlaps_for_frame(fi, false)) do
            overlaps_total = overlaps_total + 1
            if #result.overlaps < opts.max_overlaps then table.insert(result.overlaps, entry) end
        end
    end
    result.summary = {total_layers=#select_layers(spr, nil), layers_checked=#targets, total_cels=total,
                       overlaps=#result.overlaps, overlaps_total=overlaps_total,
                       overlaps_truncated=overlaps_total > #result.overlaps, out_of_range=#result.out_of_range,
                       out_of_range_total=out_of_range_total, out_of_range_truncated=out_of_range_total > #result.out_of_range}
    return result
end

function quality.animation_sanitize(opts, output)
    local spr = assert(app.activeSprite, "No active sprite")
    local first, last, targets, in_ranges, overlaps_for_frame = prepare_audit(spr, opts)
    local order = opts.layer_order and select_layers(spr, opts.layer_order) or nil
    local ensure = opts.ensure_layers and select_layers(spr, opts.ensure_layers) or {}
    if order then
        for _, layer in ipairs(order) do
            if layer.parent ~= order[1].parent then error("layer_order requires sibling layers with the same parent") end
        end
    end
    for _, layer in ipairs(ensure) do
        if layer.isTilemap then error("ensure_layers requires image layers") end
    end
    local report_only = opts.report_only
    local result = {frames={start=first, ["end"]=last}, reordered=false, ensured=0, out_of_range=0,
                    opacity_set=0, deleted=0, layer_stats={}, alerts={}, overlap_samples={}}
    local analysis = {total_layers=#select_layers(spr, nil), layers_checked=#targets, total_cels=0,
                      empty_frames=0, overlaps=0, overlaps_total=0, overlaps_truncated=false, inactive_layers={}}
    result.analysis = analysis
    local stats, changed = {}, false
    for _, layer in ipairs(targets) do
        stats[layer.id] = {layer=layers.path(layer), frames_active=0, cel_count=0, full_canvas_cels=0}
    end
    app.transaction(function()
        if order and #order > 0 then
            local siblings, ordered, seen = order[1].parent.layers, {}, {}
            for _, layer in ipairs(order) do table.insert(ordered, layer); seen[layer.id] = true end
            for _, layer in ipairs(siblings) do if not seen[layer.id] then table.insert(ordered, layer) end end
            for index, layer in ipairs(ordered) do
                if layer.stackIndex ~= index then
                    result.reordered = true
                    if not report_only then layer.stackIndex = index; changed = true end
                end
            end
        end
        for _, layer in ipairs(ensure) do
            for fi = first, last do
                if not layer:cel(spr.frames[fi]) then
                    result.ensured = result.ensured + 1
                    if not report_only then
                        spr:newCel(layer, spr.frames[fi], Image(spr.width, spr.height, spr.colorMode), Point(0, 0))
                        changed = true
                    end
                end
            end
        end
        for fi = first, last do
            local has_cel = false
            for _, layer in ipairs(targets) do
                local cel, stat = layer:cel(spr.frames[fi]), stats[layer.id]
                if cel then
                    has_cel=true; analysis.total_cels=analysis.total_cels+1
                    stat.frames_active=stat.frames_active+1; stat.cel_count=stat.cel_count+1
                    if cel.image.width == spr.width and cel.image.height == spr.height then stat.full_canvas_cels=stat.full_canvas_cels+1 end
                    local x,y,w,h=cel.position.x,cel.position.y,cel.image.width,cel.image.height
                    if not stat.bounds then stat.bounds={x,y,x+w,y+h}
                    else
                        stat.bounds={math.min(stat.bounds[1],x), math.min(stat.bounds[2],y), math.max(stat.bounds[3],x+w), math.max(stat.bounds[4],y+h)}
                    end
                    if not in_ranges(layer, fi) then
                        result.out_of_range=result.out_of_range+1
                        if not report_only then
                            if opts.out_of_range_action == "delete_cels" then
                                spr:deleteCel(cel); result.deleted=result.deleted+1; changed=true
                            elseif opts.out_of_range_action == "set_opacity_zero" and cel.opacity ~= opts.out_of_range_opacity then
                                cel.opacity=opts.out_of_range_opacity; result.opacity_set=result.opacity_set+1; changed=true
                            end
                        end
                    end
                end
            end
            if not has_cel then analysis.empty_frames=analysis.empty_frames+1 end
            for _, overlap in ipairs(overlaps_for_frame(fi, opts.ignore_full_canvas_overlaps)) do
                analysis.overlaps_total=analysis.overlaps_total+1
                if #result.overlap_samples < opts.max_overlaps then table.insert(result.overlap_samples, overlap) end
            end
        end
    end)
    analysis.overlaps=analysis.overlaps_total
    analysis.overlaps_truncated=analysis.overlaps_total > #result.overlap_samples
    for _, layer in ipairs(targets) do
        local stat=stats[layer.id]
        if stat.cel_count == 0 then table.insert(analysis.inactive_layers, layers.path(layer)) end
        if opts.include_stats then table.insert(result.layer_stats, stat) end
        if stat.full_canvas_cels > 0 then table.insert(result.alerts, "full_canvas_cels:" .. json.encode(layers.path(layer))) end
    end
    if analysis.empty_frames > 0 then table.insert(result.alerts, "empty_frames_detected") end
    if result.out_of_range > 0 then table.insert(result.alerts, "cels_out_of_range") end
    if changed then return project.save(spr, output, {}, result) end
    return {changed = false, layer_paths = {}, data = result}
end

return quality
