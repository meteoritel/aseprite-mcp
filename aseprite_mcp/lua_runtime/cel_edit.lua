local cels = require("lua_runtime.cels")
local layers = require("lua_runtime.layers")
local project = require("lua_runtime.project")
local rgba = app.pixelColor
local MAX_CEL_EDGE = 65535
local MAX_CEL_AREA = 4194304
local edits = {}
local Batch = {}
Batch.__index = Batch
local State = {}
State.__index = State

function edits.visible_equal(first, second)
    return first == second or (rgba.rgbaA(first) == 0 and rgba.rgbaA(second) == 0)
end

function edits.in_canvas(sprite, x, y)
    return x >= 0 and y >= 0 and x < sprite.width and y < sprite.height
end

function edits.batch(sprite)
    return setmetatable({
        sprite = sprite, records = {}, states = {}, order = {}, creation_order = {}, paths = {},
    }, Batch)
end

function Batch:state(ref, frame_index, create)
    local frame = cels.require_frame(self.sprite, frame_index)
    local layer = layers.find(self.sprite, ref)
    if layer and (layer.isGroup or layer.isTilemap) then
        error("Local pixel edits require a leaf image layer: " .. layers.ref_text(ref))
    end
    local path = layer and layers.path(layer) or {layers.creatable_name(ref)}
    local layer_key = json.encode(path)
    local record = self.records[layer_key]
    if not layer and (not path[1] or not create and not (record and record.created)) then
        error("Layer " .. layers.ref_text(ref) .. " not found. Existing layers: [" .. layers.names(self.sprite)
            .. "]; call add_group / add_layer (step 2) first before targeting nested paths or create_if_missing=false")
    end
    if not record then
        record = {path = path, layer = layer, created = false}
        self.records[layer_key] = record
    end

    local key = layer_key .. ":" .. frame_index
    local state = self.states[key]
    if not state then
        local cel = layer and layer:cel(frame) or nil
        state = setmetatable({
            batch = self, sprite = self.sprite, key = key, record = record, frame = frame,
            cel = cel, image = cel and cel.image, origin = cel and cel.position,
            created = false, values = {},
        }, State)
        if _G.CEL_EDIT_METRICS then
            state.metrics = {allocations = 0, allocated_area = 0}
            _G.CEL_EDIT_METRICS[key] = state.metrics
        end
        self.states[key] = state
        self.order[#self.order + 1] = state
    end
    if not create and not state.cel and not state.created then
        error("No cel on requested layer/frame; draw on it first (step 2) or omit create_if_missing=false")
    end
    return state
end

function State:original(x, y)
    if not self.image then return 0 end
    local lx, ly = x - self.origin.x, y - self.origin.y
    if lx < 0 or ly < 0 or lx >= self.image.width or ly >= self.image.height then return 0 end
    return self.image:getPixel(lx, ly)
end

function State:get(x, y)
    return self.values[y * self.sprite.width + x] or self:original(x, y)
end

function State:put(x, y, value)
    if not edits.in_canvas(self.sprite, x, y) then return false end
    local key = y * self.sprite.width + x
    local first = self:original(x, y)
    if edits.visible_equal(self.values[key] or first, value) then return false end
    if edits.visible_equal(first, value) then
        self.values[key] = nil
    else
        self.values[key] = rgba.rgbaA(value) == 0 and 0 or value
    end

    -- Logical creation survives cancellation of later pixels, but never a clipped or identical write.
    local record = self.record
    if not record.changed then
        record.changed = true
        local batch = self.batch
        batch.paths[#batch.paths + 1] = record.path
        if not record.layer then
            record.created = true
            batch.creation_order[#batch.creation_order + 1] = record
        end
    end
    if not self.cel then self.created = true end
    return true
end

function State:clear(rect)
    local right = math.min(self.sprite.width, rect.x + rect.width)
    local bottom = math.min(self.sprite.height, rect.y + rect.height)
    for y = math.max(0, rect.y), bottom - 1 do
        for x = math.max(0, rect.x), right - 1 do
            self:put(x, y, 0)
        end
    end
end

function State:blend(source, dest_x, dest_y)
    local left, top = math.max(0, dest_x), math.max(0, dest_y)
    local right = math.min(self.sprite.width, dest_x + source.width)
    local bottom = math.min(self.sprite.height, dest_y + source.height)
    if right <= left or bottom <= top then return nil end

    local surface = Image(right - left, bottom - top, self.sprite.colorMode)
    for y = top, bottom - 1 do
        for x = left, right - 1 do
            surface:putPixel(x - left, y - top, self:get(x, y))
        end
    end
    surface:drawImage(source, Point(dest_x - left, dest_y - top))
    for y = top, bottom - 1 do
        for x = left, right - 1 do
            self:put(x, y, surface:getPixel(x - left, y - top))
        end
    end
    return {x = left, y = top, width = surface.width, height = surface.height}
end

local function result_bounds(state)
    if not next(state.values) then
        if state.created then return Rectangle(0, 0, 1, 1) end
        return nil
    end
    local left, top, right, bottom = state.sprite.width, state.sprite.height, 0, 0
    local image, origin = state.image, state.origin
    if image then
        left, top = origin.x, origin.y
        right, bottom = left + image.width, top + image.height
    end
    -- Outside the original image, transparent writes have already cancelled to zero.
    for key in pairs(state.values) do
        local x, y = key % state.sprite.width, key // state.sprite.width
        left, top = math.min(left, x), math.min(top, y)
        right, bottom = math.max(right, x + 1), math.max(bottom, y + 1)
    end
    local width, height = right - left, bottom - top
    local expanded = not image or width ~= image.width or height ~= image.height
    if expanded and (width > MAX_CEL_EDGE or height > MAX_CEL_EDGE or width * height > MAX_CEL_AREA) then
        error("Cel expansion exceeds the image budget: " .. width .. "x" .. height
            .. "; limit " .. MAX_CEL_AREA .. " pixels and " .. MAX_CEL_EDGE .. " per edge")
    end
    return Rectangle(left, top, width, height)
end

local function record_allocation(state, image)
    local metrics = state.metrics
    if not metrics then return end
    metrics.allocations = metrics.allocations + 1
    metrics.allocated_area = metrics.allocated_area + image.width * image.height
end

local function write_result(state, rect)
    local old, cel = state.image, state.cel
    local layer = state.record.layer
    local expanded = old and (old.width ~= rect.width or old.height ~= rect.height)
    local linked = cel and cels.is_linked(cel)
    local image
    if not old or expanded then
        image = Image(rect.width, rect.height, state.sprite.colorMode)
        record_allocation(state, image)
        if old then
            -- Normal compositing loses the RGB channels of transparent pixels.
            local dx, dy = state.origin.x - rect.x, state.origin.y - rect.y
            for y = 0, old.height - 1 do
                for x = 0, old.width - 1 do
                    image:putPixel(x + dx, y + dy, old:getPixel(x, y))
                end
            end
        end
    elseif linked then
        local replacement = cels.replace_linked(cel, old, state.origin)
        image = replacement.image
        record_allocation(state, image)
    else
        image = old
    end
    for key, value in pairs(state.values) do
        local x, y = key % state.sprite.width, key // state.sprite.width
        image:putPixel(x - rect.x, y - rect.y, value)
    end
    if not cel then
        state.sprite:newCel(layer, state.frame, image, Point(rect.x, rect.y))
    elseif expanded and linked then
        cels.replace_linked(cel, image, Point(rect.x, rect.y))
    elseif expanded then
        cel.image = image
        cel.position = Point(rect.x, rect.y)
    end
end

function Batch:finish(palette_changed)
    local changed = palette_changed or false
    for _, state in ipairs(self.order) do
        state.rect = result_bounds(state)
        if state.rect then changed = true end
    end
    if not changed then return false, {} end

    app.transaction(function()
        for _, record in ipairs(self.creation_order) do
            record.layer = self.sprite:newLayer()
            record.layer.name = record.path[1]
        end
        for _, state in ipairs(self.order) do
            if state.rect then write_result(state, state.rect) end
        end
    end)
    return true, self.paths
end

function Batch:save(output, data)
    local changed, paths = self:finish()
    if not changed then return {changed = false, layer_paths = paths, data = data} end
    return project.save(self.sprite, output, paths, data)
end

return edits
