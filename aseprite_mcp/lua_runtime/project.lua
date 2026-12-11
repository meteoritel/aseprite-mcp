local project = {}

function project.save(sprite, output, layer_paths, data)
    sprite:saveAs(output)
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
