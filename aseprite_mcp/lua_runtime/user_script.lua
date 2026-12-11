local project = require("lua_runtime.project")
local user_script = {}

function user_script.run_managed_script(args, output)
    local sprite = assert(app.activeSprite, "Could not open the target sprite")
    local file = assert(io.open(args.script, "rb"))
    local source = file:read("a")
    file:close()
    local run = assert(load(source, "@user-script", "t"))
    run()
    return project.save(sprite, output, {})
end

return user_script
