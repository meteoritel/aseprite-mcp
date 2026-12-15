# Atlas & UI Migration

Open this guide when migrating an existing PNG atlas into an editable `.aseprite` project, generating slices from icon groups, or patching selected regions of an existing UI PNG while keeping all surrounding regions unchanged. For general static craft and 1× review gates, see [Pixel Art Craft](pixel-art-craft.md).

## 1. Migrating a PNG Atlas to Native Layers & Slices

1. Inspect the source PNG read-only with `review_frame` (`frame_index=1`, `grid_mode="none"`) to confirm dimensions, partial transparency, margins, and region coordinates.
2. Initialize a single-frame `.aseprite` project with `call_tool` -> `create_atlas_project`, mapping each source rectangle to its exact destination `layer_path` and optional named `slice`. Use a project path distinct from the source PNG (absolute unless `ASEPRITE_MCP_WORKSPACE` is configured); pass `overwrite=true` only after checking any existing destination.
3. Compare migrated regions at 1× against the source PNG (`review_contact_sheet` with `scale=1`), confirming region coverage, visible RGBA including partial transparency, transparent margins, and slice coordinates. Apply silhouette and value gates from [Pixel Art Craft](pixel-art-craft.md) to any region you redraw.
4. Deliver the original-size PNG and named slice UV manifest with `call_tool` -> `export_atlas`.

For a single-frame atlas organized into per-icon child groups, use `call_tool` -> `create_group_slices` to seed named slices from container children, adjust slice bounds to keep intentional margins, and use `call_tool` -> `export_group_sprites` when each exported PNG must isolate one child group's visible composite from overlapping artwork.

Requires an existing source PNG (creates a new single-frame `.aseprite` project):

**Example (`call_tool` -> `create_atlas_project`)**:

```json
{"name": "create_atlas_project", "arguments": {"filename": "D:/art/ui_atlas.aseprite", "image_path": "D:/art/ui_atlas.png", "regions": [{"source": {"x": 0, "y": 0, "width": 64, "height": 64}, "layer_path": ["base"]}, {"source": {"x": 0, "y": 0, "width": 64, "height": 16}, "layer_path": ["marks"], "slice": {"name": "state_row_0"}}]}}
```

Requires an existing single-frame `.aseprite` project with the named slices defined:

**Example (`call_tool` -> `export_atlas`)**:

```json
{"name": "export_atlas", "arguments": {"filename": "D:/art/ui_atlas.aseprite", "output_filename": "D:/art/ui_atlas_out.png", "data_filename": "D:/art/ui_atlas_out.json", "slice_names": ["state_row_0"]}}
```

## 2. Patching Selected Regions of an Existing UI PNG

Use this loop when only specific rows or sub-rectangles of a layered UI PNG may change and every other pixel must remain equivalent in decoded RGBA. Work in a dedicated temporary `.aseprite` project until the exported PNG is verified.

1. **Measure without full-atlas grid conversion**: Read the canvas dimensions and exact edit rectangles visually via `review_frame` (`frame_index=1`, `grid_mode="none"`). Read only small target rectangles via `get_sprite_map(..., region=...)`; reuse a reviewed `region` object unchanged.
2. **Initialize clean layer separation**: Call `create_atlas_project` to copy the full source PNG onto a base layer, add editable overlay layer(s) for replaced marks or states, and attach slices to the real row/state rectangles.
3. **Capture a full-canvas baseline**: Call `review_frame` with `frame_index=1`, `grid_mode="none"`, `preview_scale="auto"` (no `region` crop) and save `snapshot_id`. This full-canvas baseline is required later to confirm no edit leaked outside the permitted rectangles.
4. **Read local patches without palette collisions**:
   - Two independent `get_sprite_map` calls each auto-assign characters starting from `"0"`, so both can map `"0"` to completely different colors.
   - Keep each readback's own `palette` on its respective map in `draw_sprite_maps` (a map-level `palette` replaces the batch palette in full), **or** pass the first readback's `palette` into the second `get_sprite_map` and use the extended palette returned by the second call as the shared batch palette.
   - Apply patches atomically in one `draw_sprite_maps` call targeting only the permitted rectangles and layers; set `erase_transparent` intentionally (`true` to clear transparent cells, `false` to preserve underlying pixels).
5. **Handle high-color regions (>62 colors) safely**:
   - Single-character grids hold at most 62 distinct non-transparent colors (`get_sprite_map` with `max_colors=0` fails above that limit; setting `max_colors>0` quantizes and sets `lossy=true`).
   - **Never write a `lossy=true` quantized grid back onto a fidelity-critical area.** Instead shrink the ROI below the color limit, copy/import pixels natively (`create_atlas_project`, `import_image_as_layer`, or `call_tool` -> `copy_region`), or inspect exact RGBA values with `call_tool` -> `get_pixels_rect` / `get_composite_rect`.
6. **Verify full-canvas boundaries before exporting**:
   - Review the **full canvas** (no `region` crop) with the saved `before_id` and `grid_mode="none"`, and confirm `changes.composite.changed_bounds` falls strictly inside the permitted edit rectangle(s). An ROI-cropped `review_frame` diff only inspects pixels inside that ROI and cannot prove pixels outside it remained unchanged.
   - If the `before_id` snapshot expired, recapture current state for inspection, but do not claim the new snapshot proves prior unchangedness; verify against the original source PNG instead.
7. **Export at 1×**: Export with `export_frame` (`scale=1`) or `export_atlas`, keeping the editable overlay layer intact in the `.aseprite` master.

## 3. Decoded RGBA & Hidden-RGB Fidelity Rules

- **Compare decoded pixels, not PNG file bytes**: Re-exported PNG files can have different compression streams while decoding to identical RGBA pixels. Never use quantized character maps (`lossy=true`) to prove lossless preservation.
- **Hidden RGB on fully transparent pixels (`alpha == 0`)**:
  - `review_frame`'s pixel diff (`changes`) treats two fully transparent pixels as identical even if their hidden RGB channels differ.
  - Pure PNG exporters with `png_encoding="auto"` or `"indexed"` also collapse every `alpha == 0` pixel to palette index 0 `(0, 0, 0, 0)`.
  - Decide whether hidden RGB under `alpha == 0` is part of the target contract. When hidden transparent RGB must be preserved verbatim, keep `png_encoding="default"` and verify decoded RGBA outside the edited rectangles directly.
