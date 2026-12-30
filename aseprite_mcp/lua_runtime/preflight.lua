local capability = "script parameters"
local ok, message = pcall(function()
    assert(app.params.probe == "aseprite-mcp", "--script-param did not reach Lua")

    capability = "JSON encode/decode"
    local encoded = json.encode({probe = app.params.probe})
    assert(json.decode(encoded).probe == app.params.probe, "JSON round trip failed")

    capability = "in-memory pixel read/write"
    local image = Image(1, 1, ColorMode.RGB)
    local pixel = app.pixelColor.rgba(17, 34, 51, 127)
    image:putPixel(0, 0, pixel)
    assert(image:getPixel(0, 0) == pixel, "pixel round trip failed")
end)

if ok then
    print("aseprite-mcp: ok")
else
    print("aseprite-mcp: missing " .. capability .. ": " .. tostring(message))
end
