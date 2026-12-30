local project = {}

-- Legacy ASE color packets update entries but cannot shorten a palette. Aseprite can
-- select that encoding on save even when a later frame uses fewer colors.
local function shrinking_palettes(sprite)
    local palettes = sprite.palettes
    local shorter
    for index = 2, #palettes do
        local palette = palettes[index]
        if #palette < #palettes[index - 1] then
            shorter = shorter or {}
            shorter[palette.frameNumber] = palette
        end
    end
    return shorter
end

local PALETTE_CHUNK = 0x2019

local function palette_size_recorded(source, count, expected)
    local start = assert(source:seek())
    local recorded
    for index = 1, count do
        local size, kind = string.unpack("<I4I2", assert(source:read(6)))
        if kind == PALETTE_CHUNK then
            -- Even a partial update carries the full palette length.
            recorded = string.unpack("<I4", assert(source:read(4)))
            break
        end
        assert(source:seek("cur", size - 6))
    end
    assert(source:seek("set", start))
    return recorded == expected
end

local function palette_chunk(palette)
    local entries = {}
    for index = 0, #palette - 1 do
        entries[index + 1] = string.pack("<I2I4", 0, palette:getColor(index).rgbaPixel & 0xffffffff)
    end
    local colors = table.concat(entries)
    return string.pack("<I4I2I4I4I4xxxxxxxx", 26 + #colors, PALETTE_CHUNK, #palette, 0, #palette - 1) .. colors
end

local function save_shrinking_palettes(sprite, output, shorter)
    local native = output .. ".ase"
    sprite:saveAs(native)
    local source <close> = assert(io.open(native, "rb"))
    local target <close> = assert(io.open(output, "wb"))
    assert(target:write(source:read(128)))
    for frame = 1, #sprite.frames do
        local header = assert(source:read(16))
        local size, magic, count, timing, extended = string.unpack("<I4I2I2I4I4", header)
        local chunks = extended > 0 and extended or count
        local palette = shorter[frame]
        local extra = ""
        if palette and not palette_size_recorded(source, chunks, #palette) then
            extra = palette_chunk(palette)
            local total = chunks + 1
            header = string.pack("<I4I2I2I4I4", size + #extra, magic, math.min(total, 0xffff), timing, total)
        end
        assert(target:write(header))
        local remaining = size - 16
        while remaining > 0 do
            local block = assert(source:read(math.min(remaining, 65536)))
            assert(target:write(block))
            remaining = remaining - #block
        end
        assert(target:write(extra))
    end
    local length = assert(target:seek())
    assert(target:seek("set", 0))
    assert(target:write(string.pack("<I4", length)))
    assert(target:flush())
end

function project.save(sprite, output, layer_paths, data)
    local shorter = shrinking_palettes(sprite)
    if shorter then
        save_shrinking_palettes(sprite, output, shorter)
    else
        sprite:saveAs(output)
    end
    return {changed = true, layer_paths = layer_paths, data = data}
end

function project.record_target(layer_paths, path)
    local stamp = json.encode(path)
    for _, recorded in ipairs(layer_paths) do
        if json.encode(recorded) == stamp then return end
    end
    layer_paths[#layer_paths + 1] = path
end

return project
