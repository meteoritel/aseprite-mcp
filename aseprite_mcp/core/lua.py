"""Reusable Lua snippets shared by tool modules.

These are embedded at the top of generated batch scripts. Scripts built
with them should print "ERROR:<message>" to signal failure and be run
through AsepriteCommand.execute_lua_script_checked.
"""

from .commands import lua_escape
from .contracts import LayerRef


def lua_layer_ref(ref: LayerRef) -> str:
    if isinstance(ref, list):
        if not ref or any(not isinstance(segment, str) or not segment for segment in ref):
            from mcp.server.mcpserver.exceptions import ToolError
            raise ToolError("A layer path needs nonempty name segments")
        return "{" + ",".join('"' + lua_escape(part) + '"' for part in ref) + "}"
    return '"' + lua_escape(ref) + '"'


def lua_layer_refs(refs) -> str:
    return "{" + ",".join(lua_layer_ref(ref) for ref in refs) + "}"


# Resolve a layer by name, searching inside groups.
#
#   1. An exact full-name match (including any "/") is tried first, breadth-
#      first, so a shallower layer wins over a deeper namesake and a layer or
#      group whose own name contains "/" is reachable directly.
#   2. Otherwise the name is read as a "group/child" path. Aseprite allows "/"
#      inside names, so segments are matched longest-prefix-first with
#      backtracking: "abc/x/y" resolves a group named "abc/x" then child "y",
#      yet a genuine "abc" -> "x" -> "y" hierarchy still resolves because a
#      dead-end longer prefix falls back to the shorter one. When two parses
#      are both valid the longest leading group name wins.
#
# Used for *operation* lookups — duplicate-name guards must stay top-level,
# since Aseprite permits the same name in different groups.
FIND_LAYER = """
local function layer_ref_text(ref)
    if type(ref) == "string" then return ref end
    return json.encode(ref)
end

local function layer_path(layer)
    local path = {}
    local sprite = layer.sprite
    while layer and layer ~= sprite do
        table.insert(path, 1, layer.name)
        layer = layer.parent
    end
    return path
end

local function remember_target(layer)
    if layer and _aseprite_edit_targets then
        local path = layer_path(layer)
        local key = json.encode(path)
        for _, previous in ipairs(_aseprite_edit_targets) do
            if json.encode(previous) == key then return layer end
        end
        table.insert(_aseprite_edit_targets, path)
    end
    return layer
end

local function find_layer(spr, name)
    if type(name) ~= "string" then
        if #name == 0 then error("Layer path must not be empty") end
        local layers, target = spr.layers, nil
        for index, segment in ipairs(name) do
            target = nil
            for _, layer in ipairs(layers) do
                if layer.name == segment then
                    if target then error("Ambiguous layer path: " .. layer_ref_text(name)) end
                    target = layer
                end
            end
            if not target then return nil end
            if index < #name then
                if not target.isGroup then return nil end
                layers = target.layers
            end
        end
        return remember_target(target)
    end
    local queue = {}
    for _, layer in ipairs(spr.layers) do queue[#queue + 1] = layer end
    local head = 1
    while head <= #queue do
        local layer = queue[head]
        head = head + 1
        if layer.name == name then return remember_target(layer) end
        if layer.isGroup then
            for _, child in ipairs(layer.layers) do queue[#queue + 1] = child end
        end
    end
    if not string.find(name, "/", 1, true) then return nil end
    local segs = {}
    for segment in string.gmatch(name, "[^/]+") do segs[#segs + 1] = segment end
    local function resolve(layers, i)
        for j = #segs, i, -1 do
            local cand = table.concat(segs, "/", i, j)
            for _, layer in ipairs(layers) do
                if layer.name == cand then
                    if j == #segs then return layer end
                    if layer.isGroup then
                        local found = resolve(layer.layers, j + 1)
                        if found then return found end
                    end
                end
            end
        end
        return nil
    end
    return remember_target(resolve(spr.layers, 1))
end
"""

# List every layer name (groups descended into), comma-separated. Used to
# give "Layer not found" errors actionable context.
LAYER_NAMES = """
local function layer_names(spr)
    local names = {}
    local function walk(layers)
        for _, layer in ipairs(layers) do
            names[#names + 1] = layer.name
            if layer.isGroup then walk(layer.layers) end
        end
    end
    walk(spr.layers)
    return table.concat(names, ", ")
end
"""

# find_layer + auto-create. Drawing tools embed this instead of FIND_LAYER:
# when `create` is true and the name is not a "group/child" path (auto-create
# never fabricates groups), a missing layer is created as a new top-level
# layer. Returns nil only when the caller must report the failure.
ENSURE_LAYER = FIND_LAYER + """

local function ensure_layer(spr, name, create)
    local layer = find_layer(spr, name)
    if layer then return layer end
    local new_name = nil
    if type(name) ~= "string" and #name == 1 then new_name = name[1]
    elseif type(name) == "string" and not string.find(name, "/", 1, true) then new_name = name end
    if create and new_name then
        layer = spr:newLayer()
        layer.name = new_name
        return remember_target(layer)
    end
    return nil
end
"""

# Replace a cel's image with a canvas-sized image anchored at (0,0) so
# sprite-global coordinates can be used directly without cel offsets.
NORMALIZE_CEL = """
local function normalize_cel(spr, layer, frame, create)
    local cel = layer:cel(frame)
    if not cel then
        if not create then return nil end
        local img = Image(spr.width, spr.height, spr.colorMode)
        return spr:newCel(layer, frame, img, Point(0, 0))
    end
    if cel.position.x == 0 and cel.position.y == 0
       and cel.image.width == spr.width and cel.image.height == spr.height then
        return cel
    end
    local img = Image(spr.width, spr.height, spr.colorMode)
    img:drawImage(cel.image, cel.position)
    cel.image = img
    cel.position = Point(0, 0)
    return cel
end
"""

EDIT_TARGET = ENSURE_LAYER + LAYER_NAMES + """
local function require_frame(spr, index)
    if index < 1 or index > #spr.frames then
        error("Frame index " .. index .. " out of range (sprite has " .. #spr.frames .. " frame(s), 1-based); call add_frame / add_frames (step 2) or copy_frame first")
    end
    return spr.frames[index]
end

local function require_layer(spr, name, create)
    if name == "" then error("Specify an explicit layer_name") end
    local layer = ensure_layer(spr, name, create)
    if not layer then
        error("Layer '" .. (type(name) ~= "string" and layer_ref_text(name) or name) .. "' not found. Existing layers: [" .. layer_names(spr) .. "]; call add_group / add_layer (step 2) first, or inspect layers with get_sprite_info (step 3).")
    end
    if layer.isGroup then error("Layer '" .. (type(name) ~= "string" and layer_ref_text(name) or name) .. "' is a group; select a leaf layer") end
    return layer
end

local function require_cel(spr, layer, index, create)
    local frame = require_frame(spr, index)
    local cel = layer:cel(frame)
    if not cel and create then
        cel = spr:newCel(layer, frame, Image(spr.width, spr.height, spr.colorMode), Point(0, 0))
    end
    if not cel then error("No cel on layer '" .. layer.name .. "' at frame " .. index .. "; draw pixels with draw_sprite_maps / draw_pixels_at (step 2) or call create_cel first") end
    return cel
end
"""

# Bounds-guarded putPixel.
PSET = """
local function pset(img, x, y, color)
    if x >= 0 and y >= 0 and x < img.width and y < img.height then
        img:putPixel(x, y, color)
    end
end
"""

CEL_COPIES = """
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
"""

# RGB <-> HSL conversion. h in [0,360), s and l in [0,1].
HSL = """
local function rgb_to_hsl(r, g, b)
    r, g, b = r / 255, g / 255, b / 255
    local maxc = math.max(r, g, b)
    local minc = math.min(r, g, b)
    local l = (maxc + minc) / 2
    if maxc == minc then return 0, 0, l end
    local d = maxc - minc
    local s
    if l > 0.5 then s = d / (2 - maxc - minc) else s = d / (maxc + minc) end
    local h
    if maxc == r then
        h = (g - b) / d
        if g < b then h = h + 6 end
    elseif maxc == g then
        h = (b - r) / d + 2
    else
        h = (r - g) / d + 4
    end
    return h * 60, s, l
end

local function hsl_to_rgb(h, s, l)
    h = h % 360
    if s <= 0 then
        local v = math.floor(l * 255 + 0.5)
        return v, v, v
    end
    local c = (1 - math.abs(2 * l - 1)) * s
    local hp = h / 60
    local x = c * (1 - math.abs(hp % 2 - 1))
    local r1, g1, b1 = 0, 0, 0
    if hp < 1 then r1, g1, b1 = c, x, 0
    elseif hp < 2 then r1, g1, b1 = x, c, 0
    elseif hp < 3 then r1, g1, b1 = 0, c, x
    elseif hp < 4 then r1, g1, b1 = 0, x, c
    elseif hp < 5 then r1, g1, b1 = x, 0, c
    else r1, g1, b1 = c, 0, x end
    local m = l - c / 2
    return math.floor((r1 + m) * 255 + 0.5),
           math.floor((g1 + m) * 255 + 0.5),
           math.floor((b1 + m) * 255 + 0.5)
end
"""
