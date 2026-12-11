local layers = {}

function layers.ref_text(ref)
    return type(ref) == "string" and ref or json.encode(ref)
end

function layers.path(layer)
    local path = {}
    local sprite = layer.sprite
    while layer and layer ~= sprite do
        table.insert(path, 1, layer.name)
        layer = layer.parent
    end
    return path
end

local function find_exact(siblings, path)
    local target
    for index, segment in ipairs(path) do
        target = nil
        for _, layer in ipairs(siblings) do
            if layer.name == segment then
                if target then
                    error("Ambiguous layer path: " .. layers.ref_text(path))
                end
                target = layer
            end
        end
        if not target then return nil end
        if index < #path then
            if not target.isGroup then return nil end
            siblings = target.layers
        end
    end
    return target
end

local function find_by_name(siblings, name)
    local queue = {}
    for _, layer in ipairs(siblings) do
        queue[#queue + 1] = layer
    end
    local head = 1
    while head <= #queue do
        local layer = queue[head]
        head = head + 1
        if layer.name == name then return layer end
        if layer.isGroup then
            for _, child in ipairs(layer.layers) do
                queue[#queue + 1] = child
            end
        end
    end
end

-- A group name can itself contain a slash. Try the longest prefix first.
local function find_by_segments(siblings, segments, first)
    for last = #segments, first, -1 do
        local name = table.concat(segments, "/", first, last)
        for _, layer in ipairs(siblings) do
            if layer.name == name then
                if last == #segments then return layer end
                if layer.isGroup then
                    local descendant = find_by_segments(layer.layers, segments, last + 1)
                    if descendant then return descendant end
                end
            end
        end
    end
end

function layers.find(sprite, ref)
    if type(ref) == "table" then
        return find_exact(sprite.layers, ref)
    end
    local match = find_by_name(sprite.layers, ref)
    if match or not ref:find("/", 1, true) then return match end

    local segments = {}
    for segment in ref:gmatch("[^/]+") do
        segments[#segments + 1] = segment
    end
    return find_by_segments(sprite.layers, segments, 1)
end

local function collect_names(siblings, names)
    for _, layer in ipairs(siblings) do
        names[#names + 1] = layer.name
        if layer.isGroup then
            collect_names(layer.layers, names)
        end
    end
end

function layers.names(sprite)
    local names = {}
    collect_names(sprite.layers, names)
    return table.concat(names, ", ")
end

function layers.creatable_name(ref)
    if type(ref) == "table" then
        if #ref == 1 then return ref[1] end
    elseif not ref:find("/", 1, true) then
        return ref
    end
end

function layers.require_leaf(sprite, ref, create)
    if ref == "" then error("Specify an explicit layer_name") end
    local layer = layers.find(sprite, ref)
    if not layer and create then
        local name = layers.creatable_name(ref)
        if name then
            layer = sprite:newLayer()
            layer.name = name
        end
    end
    if not layer then
        error("Layer '" .. layers.ref_text(ref) .. "' not found. Existing layers: [" .. layers.names(sprite)
            .. "]; call add_group / add_layer (step 2) first, or inspect layers with get_sprite_info (step 3).")
    end
    if layer.isGroup then
        error("Layer '" .. layers.ref_text(ref) .. "' is a group; select a leaf layer")
    end
    return layer
end

function layers.require_existing(sprite, ref)
    local layer = layers.find(sprite, ref)
    if not layer then
        error("Layer '" .. layers.ref_text(ref) .. "' not found. Existing layers: [" .. layers.names(sprite)
            .. "]; call add_layer (step 2) first or check get_sprite_info (step 3).")
    end
    return layer
end

function layers.require_group(sprite, ref)
    local group = layers.find(sprite, ref)
    if not group then
        error("Group '" .. layers.ref_text(ref) .. "' not found. Existing layers: [" .. layers.names(sprite)
            .. "]; call add_group (step 2) first, or inspect groups with get_sprite_info (step 3).")
    end
    if not group.isGroup then error("Target is not a group") end
    return group
end

return layers
