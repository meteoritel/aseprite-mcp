local paths = app.params
local entry_search = app.fs.joinPath(paths.runtime, "?.lua") .. ";"
local search_path = package.path
-- Aseprite prepends the entry directory, which exposes bare module names.
if search_path:sub(1, #entry_search) == entry_search then
    search_path = search_path:sub(#entry_search + 1)
end
local package_search = app.fs.joinPath(app.fs.filePath(paths.runtime), "?.lua")
package.path = package_search .. ";" .. search_path

local modules = {
    add_frames = "animation",
    set_frame_duration_all = "animation",
    set_frame_durations = "animation",
    set_layer_visibility = "animation",
    set_layer_opacity = "animation",
    duplicate_frame_range = "animation",
    set_cel_position = "animation",
    offset_cel_positions = "animation",
    create_cel = "animation",
    clear_cel = "animation",
    copy_cel = "animation",
    copy_frame = "animation",
    propagate_frame_to_range = "animation",
    set_tag = "animation",
    propagate_cels = "animation",
    tween_cel_positions_eased = "animation",
    oscillate_cel_positions = "animation",
    tween_cel_opacity_eased = "animation",
    tween_cel_scale_eased = "animation",
    delete_frame = "animation",
    delete_tag = "animation",
    set_cel_opacity = "animation",
    create_tilemap_layer = "tilemap",
    draw_on_tile = "tilemap",
    set_tiles = "tilemap",
    get_tile_at = "tilemap",
    get_tilemap_info = "tilemap",
    create_slice = "slices",
    create_group_slices = "slices",
    set_slice_center = "slices",
    set_slice_pivot = "slices",
    list_slices = "slices",
    delete_slice = "slices",
    render_contact_frames = "review",
    render_contact_slices = "review",
    copy_sprite = "delivery",
    export_slice_project = "delivery",
    snapshot_slices = "delivery",
    read_model_spec = "delivery",
    snapshot_frames = "delivery",
    block_snapshot = "delivery",
    export_group_sprites = "delivery",
    export_animation_gifs = "delivery",
    import_image_as_layer = "delivery",
    ensure_layers_present = "quality",
    validate_scene = "quality",
    audit_animation = "quality",
    animation_sanitize = "quality",
    delete_layer = "layer_edits",
    rename_layer = "layer_edits",
    duplicate_layer = "layer_edits",
    reorder_layer = "layer_edits",
    set_layer_blend_mode = "layer_edits",
    merge_layer_down = "layer_edits",
    flatten_sprite = "layer_edits",
    flip_layer = "transform",
    rotate_layer = "transform",
    resize_canvas = "transform",
    crop_canvas = "transform",
    move_region = "selection",
    copy_region = "selection",
    erase_region = "selection",
    erase_color = "selection",
    copy_mapped_frames = "timeline",
    merge_sprites_as_frames = "timeline",
    add_group = "canvas",
    add_layer = "canvas",
    adjust_brightness_contrast = "native_filters",
    adjust_hsl = "effects",
    adjust_hsl_native = "native_filters",
    apply_convolution = "native_filters",
    apply_dither_gradient = "effects",
    apply_dither_pattern = "effects",
    apply_gradient_rect = "drawing",
    compare_frames = "analysis",
    create_canvas = "canvas",
    update_model_project = "canvas",
    create_atlas_project = "canvas",
    create_layered_sprite = "sprite_maps",
    draw_ellipse_at = "drawing",
    draw_dither_detail = "effects",
    draw_geometry = "geometry",
    draw_line_at = "drawing",
    draw_pixels_at = "drawing",
    draw_rectangle_at = "drawing",
    draw_sprite_maps = "sprite_maps",
    drop_shadow = "effects",
    extract_palette = "native_filters",
    fill_area_at = "drawing",
    get_composite_pixel = "pixels",
    get_composite_rect = "pixels",
    get_color_stats = "analysis",
    get_palette = "palette",
    get_pixel_color = "pixels",
    get_pixels_rect = "pixels",
    get_sprite_info = "inspection",
    get_sprite_map = "pixels",
    invert_colors = "native_filters",
    outline_cel = "effects",
    outline_native = "native_filters",
    quantize_to_palette = "palette",
    recolor_by_luminance = "palette",
    remap_colors_in_cel_range = "palette",
    replace_color = "effects",
    render_onion_skin = "analysis",
    run_managed_script = "user_script",
    sample_frame = "review",
    sample_cels = "pixels",
    clean_isolated_pixels = "pixels",
    sample_nine_slice = "review",
    set_color_mode = "palette",
    set_palette = "palette",
    stamp_text = "patch",
    stamp_ui_patch = "patch",
}

local function decode_value(value)
    if type(value) == "number" and value % 1 == 0 then
        return math.tointeger(value) or value
    end
    -- The host exposes object members through pairs and array elements by index.
    if type(value) ~= "userdata" then return value end
    local decoded = {}
    for key, item in pairs(value) do
        decoded[key] = decode_value(item)
    end
    if next(decoded) == nil then
        for index = 1, #value do
            decoded[index] = decode_value(value[index])
        end
    end
    return decoded
end

local function read_request()
    local file = assert(io.open(paths.request, "rb"))
    local encoded = file:read("a")
    file:close()

    local request = decode_value(json.decode(encoded))
    assert(type(request) == "table" and type(request.operation) == "string"
        and type(request.arguments) == "table", "Invalid Aseprite operation request")
    return request
end

local request
local function execute()
    request = read_request()
    local module = modules[request.operation]
    assert(module, "Unknown Aseprite operation: " .. request.operation)

    local handler = require("lua_runtime." .. module)[request.operation]
    return handler(request.arguments, request.project_output)
end

local function traceback(message)
    return debug.traceback(tostring(message), 2)
end

local function write_record(path, mode, ok, value)
    local response = ok and {ok = true, value = value} or {ok = false, error = value}
    local file = assert(io.open(path, mode))
    assert(file:write(json.encode(response), "\n"))
    assert(file:close())
end

local original = app.activeSprite
local ok, value = xpcall(execute, traceback)
-- Keep a complete first record even if sampling is interrupted mid-write.
local temp = paths.result .. ".tmp"
write_record(temp, "wb", ok, value)
assert(os.rename(temp, paths.result))

if ok and request.review then
    local function sample()
        local sprite = original
        if value.changed then
            sprite = assert(app.open(request.project_output), "Could not open the saved project for review")
        end
        return require("lua_runtime.review").sample(sprite, request.review)
    end
    local sampled, review = xpcall(sample, traceback)
    write_record(paths.result, "ab", sampled, review)
end
