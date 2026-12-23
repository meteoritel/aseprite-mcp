# Drawing recipes

Each JSON block below is a complete `call_tool` request targeting the active project (all edit the project). Add `arguments.filename` when working with multiple projects, choose an existing 1-based `frame_index`, and adapt positions, layers, and colors to your sprite. Fetch the full input schema for extra options via `search_tools(query="<name>", detail="call", limit=1)`.

## Polygons and paths

Use `polygon` for a closed contour with at least three points. Set `fill=true` for a solid. A `path` connects at least two points in order. Combine operations in the same `operations` array to draw on one frame in one commit. Pass optional `slice_name` on `draw_geometry` to interpret `points` in slice-local coordinates and clip pixels to that slice (`outside_slice` reports clipped points); `draw_ellipse_at`, `draw_pixels_at`, `apply_dither_gradient`, and `outline_native` remain canvas-global.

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

## Sharing one palette between geometry and grids

Keep one planned color map and feed its concrete hex strings into geometry operations while passing the character-to-hex map directly to `draw_sprite_maps`:

- Block broad fills and contours with `draw_geometry` (`polygon` with `fill=true` and `path` strokes) using the concrete hex strings from your planned palette.
- Refine small pixel marks on detail layers with `draw_sprite_maps`, passing the same character-to-hex `palette` dictionary (and `sync_palette=true` when updating the sprite's stored palette) so color assignments stay consistent across follow-up patches.
