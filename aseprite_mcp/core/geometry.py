"""Rasterize ordered polygons and paths on one native project frame."""

import json
from typing import Annotated, Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from .colors import parse_hex_color
from .commands import lua_escape
from .contracts import ContractModel, LayerRef, Point
from .lua import EDIT_TARGET, NORMALIZE_CEL


class _GeometryTarget(ContractModel):
    layer_name: LayerRef
    color: str = "#000000"
    create_if_missing: bool = True


class PolygonOperation(_GeometryTarget):
    kind: Literal["polygon"]
    points: Annotated[list[Point], Field(min_length=3)]
    fill: bool = False


class PathOperation(_GeometryTarget):
    kind: Literal["path"]
    points: Annotated[list[Point], Field(min_length=2)]
    thickness: int = 1


type GeometryOperation = Annotated[PolygonOperation | PathOperation, Field(discriminator="kind")]


def geometry_edit_lua(frame_index: int, operations: list[GeometryOperation]) -> str:
    compiled = []
    for index, operation in enumerate(operations):
        rgba = parse_hex_color(operation.color)
        if rgba is None:
            raise ToolError(f"operations[{index}].color: invalid color {operation.color!r}")
        compiled.append(dict(operation, color=rgba))
    payload = lua_escape(json.dumps(compiled, ensure_ascii=False))
    return EDIT_TARGET + NORMALIZE_CEL + _RASTERIZE + f'''
    local spr = app.activeSprite
    local frame = require_frame(spr, {frame_index})
    local operations = json.decode("{payload}")
    app.transaction(function()
        for index, operation in ipairs(operations) do
            local ok, message = pcall(apply_geometry, spr, frame, operation)
            if not ok then error("operations[" .. (index - 1) .. "]: " .. message, 0) end
        end
    end)
    save_project(spr)
    '''


_RASTERIZE = """
local function stroke_point(img, x, y, color, radius)
    for py = math.max(0, y - radius), math.min(img.height - 1, y + radius) do
        for px = math.max(0, x - radius), math.min(img.width - 1, x + radius) do
            img:putPixel(px, py, color)
        end
    end
end

local function stroke_line(img, start, finish, color, radius)
    local dx, dy = math.abs(finish.x - start.x), math.abs(finish.y - start.y)
    if dx == 0 and dy == 0 then
        stroke_point(img, start.x, start.y, color, radius)
        return
    end
    local sx, sy = finish.x >= start.x and 1 or -1, finish.y >= start.y and 1 or -1
    local horizontal = dx >= dy
    local axis = horizontal and start.x or start.y
    local limit = horizontal and img.width or img.height
    local direction = horizontal and sx or sy
    local major, minor = math.max(dx, dy), math.min(dx, dy)
    local lower, upper = -radius, limit + radius - 1
    if direction < 0 then lower, upper = upper, lower end
    local first_step = math.max(0, direction * (lower - axis))
    local last_step = math.min(major, direction * (upper - axis))

    -- Start at the visible Bresenham step without changing its rounding phase.
    for step = first_step, last_step do
        local offset = math.floor((step * (minor + 0.0)) / major + 0.5)
        local x = start.x + sx * (horizontal and step or offset)
        local y = start.y + sy * (horizontal and offset or step)
        stroke_point(img, x, y, color, radius)
    end
end

local function fill_polygon(img, points, color)
    local top, bottom = points[1].y, points[1].y
    for _, point in ipairs(points) do
        top, bottom = math.min(top, point.y), math.max(bottom, point.y)
    end
    for y = math.max(0, top), math.min(img.height - 1, bottom) do
        local nodes = {}
        local previous = points[#points]
        for _, point in ipairs(points) do
            if (point.y < y) ~= (previous.y < y) then
                nodes[#nodes + 1] = point.x + (y - point.y) * (previous.x - point.x) / (previous.y - point.y)
            end
            previous = point
        end
        table.sort(nodes)
        for index = 1, #nodes - 1, 2 do
            local left = math.max(0, math.floor(nodes[index] + 0.5))
            local right = math.min(img.width - 1, math.floor(nodes[index + 1] + 0.5))
            for x = left, right do
                img:putPixel(x, y, color)
            end
        end
    end
end

local function apply_geometry(spr, frame, operation)
    local target = require_layer(spr, operation.layer_name, operation.create_if_missing)
    if target.isTilemap then error("Geometry requires an image layer") end
    app.activeLayer = target
    app.activeFrame = frame
    local cel = normalize_cel(spr, target, frame, operation.create_if_missing)
    if not cel then error("No cel on layer '" .. target.name .. "' at frame " .. frame.frameNumber) end
    local img = cel.image
    local points = operation.points
    local color = Color(table.unpack(operation.color))
    local radius = 0
    if operation.kind == "path" then
        radius = math.max(0, math.floor(operation.thickness / 2))
    elseif operation.fill then
        fill_polygon(img, points, color)
    end
    for index = 1, #points - 1 do
        stroke_line(img, points[index], points[index + 1], color, radius)
    end
    if operation.kind == "polygon" then
        stroke_line(img, points[#points], points[1], color, 0)
    end
end
"""
