# Drawing recipes

Each JSON block is a complete `call_tool` request for an active project. These extensions edit the project. Set `arguments.filename` when using multiple projects. Choose an existing 1-based frame and adapt positions, layers and colors. Use `search_tools(query="<name>", detail="call", limit=1)` for the full input schema.

## Polygons and paths

Use `polygon` for a closed contour with at least three points. Set `fill=true` for a solid. A `path` connects at least two points in order. Combine operations in the same `operations` array to draw on one frame in one commit.

```json
{"name":"draw_geometry","arguments":{"frame_index":1,"operations":[{"kind":"polygon","layer_name":"ink","points":[{"x":1,"y":1},{"x":5,"y":5},{"x":5,"y":1}]}]}}
```

```json
{"name":"draw_geometry","arguments":{"frame_index":1,"operations":[{"kind":"path","layer_name":"ink","points":[{"x":1,"y":1},{"x":5,"y":5}]}]}}
```

## Ellipses

Set the center and positive radii. Equal radii make a circle. Add `fill=true` for a disk and `color` for its hex color.

```json
{"name":"draw_ellipse_at","arguments":{"layer_name":"ink","frame_index":1,"center_x":4,"center_y":4,"radius_x":3,"radius_y":3}}
```

## Pixels

Give each pixel integer canvas coordinates and a hex color. Put all accents for that layer and frame in `pixels`.

```json
{"name":"draw_pixels_at","arguments":{"layer_name":"ink","frame_index":1,"pixels":[{"x":0,"y":0,"color":"#EFD48B"}]}}
```

## Dither gradients

The rectangle starts at `x`, `y`. Colors transition from top to bottom by default. Set `horizontal=true` for left to right.

```json
{"name":"apply_dither_gradient","arguments":{"layer_name":"base","frame_index":1,"x":0,"y":0,"width":16,"height":16,"color_start":"#306082","color_end":"#5FCDE4","horizontal":false}}
```

## Native outlines

Choose an existing image cel. The default places the outline outside the shape with a circular neighborhood. Use `place="inside"` to keep the footprint.

```json
{"name":"outline_native","arguments":{"layer_name":"body","frame_index":1,"color":"#1E1428","place":"outside","matrix":"circle"}}
```
