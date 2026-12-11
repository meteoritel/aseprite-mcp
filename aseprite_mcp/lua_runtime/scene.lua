local layers = require("lua_runtime.layers")
local project = require("lua_runtime.project")
local scene = {}

function scene.copy_layers_between_sprites(args, output)
    local src = assert(app.activeSprite, "Source sprite not opened")
    local dst = assert(app.open(args.target), "Target sprite not opened")
    local missing = {}
    local valid = {}
    for _, name in ipairs(args.layer_names) do
        local source = layers.find(src, name)
        if source then
            if source.isGroup or source.isTilemap then error("Copy requires leaf image layers: " .. layers.ref_text(name)) end
            local target = layers.find(dst, name)
            local parent = nil
            local new_name = source.name
            if not target and type(name) ~= "string" and #name > 1 then
                local parent_path = {}
                for index = 1, #name-1 do parent_path[index] = name[index] end
                parent = layers.find(dst, parent_path)
                if not parent or not parent.isGroup then error("Destination group not found: " .. layers.ref_text(parent_path)) end
            elseif not target and type(name) == "string" then
                new_name = name
            end
            if target and (target.isGroup or target.isTilemap) then error("Destination must be an image layer: " .. layers.ref_text(name)) end
            table.insert(valid, {source=source, target=target, parent=parent, name=new_name, ref=name})
        else
            table.insert(missing, layers.ref_text(name))
        end
    end
    if #valid == 0 then
        error("None of the requested layers exist in the source: " .. table.concat(missing, ", "))
    end

    local paths = {}
    app.transaction(function()
        if args.create_missing_frames then
            while #dst.frames < #src.frames do
                dst:newFrame()
            end
        end

        for _, entry in ipairs(valid) do
            local src_layer = entry.source
            local dst_layer = entry.target or layers.find(dst, entry.ref)
            if not dst_layer then
                dst_layer = dst:newLayer()
                dst_layer.name = entry.name
                if entry.parent then dst_layer.parent = entry.parent end
            end
            project.record_target(paths, layers.path(dst_layer))
            if args.replace then
                for i = 1, #dst.frames do
                    local cel = dst_layer:cel(dst.frames[i])
                    if cel then dst:deleteCel(cel) end
                end
            end
            for i = 1, #src.frames do
                if i <= #dst.frames then
                    local src_cel = src_layer:cel(src.frames[i])
                    if src_cel then
                        local dst_cel = dst_layer:cel(dst.frames[i])
                        if dst_cel and args.replace then
                            dst:deleteCel(dst_cel)
                            dst_cel = nil
                        end
                        if not dst_cel then
                            local img = src_cel.image:clone()
                            dst:newCel(dst_layer, dst.frames[i], img, src_cel.position)
                        end
                    end
                end
            end
        end
    end)
    return project.save(dst, output, paths, missing)
end

return scene
