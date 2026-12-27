"""Pure domain tests for grid diagnostics, pixel metrics, color ramps, path rules, and companion skill links."""

from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

import pytest

from aseprite_mcp.core import commands, editing
from aseprite_mcp.core.contracts import Region, SpriteLayerRule
from aseprite_mcp.core.pixel_metrics import (
    PixelGrid, SymmetryAxis, alpha_counts, connected_components, isolated_pixels, luminance_values,
    outline_values, seam_values, symmetry_values,
)
from aseprite_mcp.core.sprite_grid import compile_layered_sprite, encode_sprite_map
from aseprite_mcp.tools import palette, sprite_map
from support import failure, map_edits, payload, run, verify_aseprite_binary

pytestmark = pytest.mark.unit


def test_batch_grid_diagnostics_aggregate_errors_majority_width_and_long_excerpts(tmp_path):
    dummy_project = tmp_path / "dummy.aseprite"
    dummy_project.write_bytes(b"placeholder")

    err = failure(sprite_map.draw_sprite_maps(
        filename=str(dummy_project),
        palette={"A": "#ff0000", "B": "#00ff00"},
        maps=map_edits([
            {"layer_name": "base", "frame_index": 1, "rows": ["AAA", "AAAA", "AAAA", "AAAA"]},
            {"layer_name": "top", "frame_index": 1, "rows": ["AZB", "ABQ"]},
        ]),
    ))
    assert "2 error(s)" in err
    assert 'maps[0] (layer_name="base")' in err
    assert "3 of 4 rows have 4 character(s) but rows[0] has 3" in err
    assert 'maps[1] (layer_name="top")' in err
    assert "Unknown character 'Z' at row 0, column 1" in err
    assert "Unknown character 'Q' at row 1, column 2" in err
    assert "Available palette keys: ['A', 'B']" in err

    long_err = failure(sprite_map.draw_sprite_maps(
        filename=str(dummy_project),
        palette={"A": "#ff0000"},
        maps=map_edits([{"layer_name": ["base"], "frame_index": 1, "rows": ["A" * 100, "A" * 99]}]),
    ))
    assert 'rows[1][75:99] = "' + "A" * 24 + '"' in long_err
    assert "column 99 (first missing cell" in long_err

    mirror_err = failure(sprite_map.draw_sprite_maps(
        filename=str(dummy_project),
        maps=map_edits([{"layer_name": "ink", "frame_index": 1, "rows": ["AB"], "palette": {"A": "#f00", "B": "#0f0"}, "mirror_x": True}]),
    ))
    assert "conflicting mirrored colours" in mirror_err.lower()

    rules = [
        SpriteLayerRule(name="base", mapping={"A": "A", "B": "A"}),
        SpriteLayerRule(name="shade", mapping={"B": "B"}),
    ]
    for bad_palette, bad_rules, fragment in [
        ({"A": "#a41", "B": "#fc8", "O": "#234"}, rules[:1], "Top layer mapping"),
        ({"A": "#a41", "B": "#fc8", "O": "#234"}, rules, "No layer mapping for 'O'"),
        ({"A": "#a418", "B": "#fc8", "O": "#234"}, rules, "must be opaque"),
    ]:
        with pytest.raises(Exception) as exc:
            compile_layered_sprite(["AB.", ".O."], bad_palette, bad_rules, ".")
        assert fragment in str(exc.value)


def test_grid_diagnostics_distinguish_missing_and_replaced_palettes_and_bound_samples(tmp_path):
    project = tmp_path / "dummy.aseprite"
    project.touch()
    patch = {"layer_name": ["art", "base"], "frame_index": 3, "rows": ["XY", "X.."]}
    missing = failure(sprite_map.draw_sprite_maps(filename=str(project), maps=map_edits([patch])))
    assert 'maps[0] (layer_name=["art", "base"]) frame_index=3' in missing
    assert "rows[0] as reference" in missing and "rows[1] has 3" in missing
    assert "shared top-level palette" in missing and '{"palette": {"X": "#8B5A2B", "Y": "#F2C48D"}}' in missing
    assert "Unknown character" not in missing

    many = failure(sprite_map.draw_sprite_maps(
        filename=str(project), palette={"X": "#abc"},
        maps=map_edits([patch | {"palette": {}, "rows": ["XXXXXXYZABC"]}]),
    ))
    assert many.count("Unknown character 'X'") == 1 and "(6 occurrence(s))" in many
    assert "column 4" in many and "column 5" not in many
    assert "11 unknown cell(s) across 6 symbol(s)" in many and "palette is empty" in many


def test_pixel_metrics_distinguish_holes_touching_edges_hidden_rgb_and_half_axes():
    clear, hidden, black, semi = (0, 0, 0, 0), (200, 80, 20, 0), (10, 10, 10, 255), (10, 10, 10, 128)
    pixels = [
        black, black, black, black,
        black, clear, black, black,
        black, black, clear, black,
        hidden, clear, semi, clear,
    ]
    grid = PixelGrid(Region(x=6, y=2, width=4, height=4), bytes(channel for px in pixels for channel in px))
    assert alpha_counts(grid, 1).samples == [(8, 5)]
    assert isolated_pixels(grid, 1).count == 0
    outline = outline_values(grid, 1)
    assert outline.count == 10 and outline.unique_colors == 1
    assert outline.top_colors[0].count == 10
    seams = seam_values(grid, 1)
    assert seams.left_right.max_delta == 0 and seams.top_bottom.max_delta == 1
    assert seam_values(PixelGrid(Region(width=1, height=1), bytes(hidden)), 1).left_right.mean_delta is None
    symmetry = symmetry_values(grid, SymmetryAxis(orientation="vertical", coordinate=7.5), 1)
    assert symmetry.deviations == 1 and symmetry.samples == [((8, 5), (8, 5))]

    empty_outline = outline_values(PixelGrid(Region(width=2, height=1), bytes([30, 40, 50, 0, 0, 0, 0, 0])), 2)
    assert empty_outline.unique_colors == 0 and empty_outline.top_colors == []
    for group in (empty_outline, empty_outline.up, empty_outline.down, empty_outline.left, empty_outline.right):
        assert group.count == 0 and group.mean_value is None

    red, green = (255, 0, 0, 255), (0, 51, 0, 255)
    blue, faint_blue = (0, 0, 102, 255), (0, 0, 102, 1)
    corner_grid = PixelGrid(Region(x=4, y=-1, width=2, height=2), bytes(red + blue + faint_blue + green))
    corner_outline = outline_values(corner_grid, 2)
    assert corner_outline.count == 4 and corner_outline.mean_value == pytest.approx(0.5)
    assert corner_outline.unique_colors == 3
    assert corner_outline.model_dump()["top_colors"] == [
        {"color": "#000066", "count": 2, "sample": (5, -1)},
        {"color": "#FF0000", "count": 1, "sample": (4, -1)},
    ]


def test_isolated_criteria_and_connected_components_distinguish_attached_accents_from_specks():
    clear = (0, 0, 0, 0)
    stem = (40, 120, 40, 255)
    flower = (180, 110, 220, 255)
    highlight = (240, 220, 255, 255)
    speck = (255, 0, 0, 180)
    pixels = [
        clear, highlight, clear, speck,
        clear, flower, clear, clear,
        stem, stem, clear, clear,
        clear, clear, clear, clear,
    ]
    grid = PixelGrid(Region(x=10, y=20, width=4, height=4), bytes(c for px in pixels for c in px))

    isolated = isolated_pixels(grid, 10)
    assert isolated.pixel_filter == "opaque_only"
    assert isolated.neighborhood == "8-connected"
    assert isolated.match_rule == "same_rgba"
    assert isolated.denominator == "opaque_pixels"
    assert isolated.transparent_handling == "excluded"
    # highlight and flower are both opaque with no same-RGBA 8-neighbor; semi-transparent speck is excluded.
    assert isolated.count == 2
    assert isolated.ratio == pytest.approx(0.5)
    assert isolated.samples == [(11, 20), (11, 21)]

    comp8 = connected_components(grid, 8, 10)
    assert comp8.connectivity == 8 and comp8.pixel_filter == "alpha_gt_0"
    assert comp8.count == 2 and comp8.largest_area == 4
    assert comp8.single_pixel_count == 1 and comp8.single_pixel_samples == [(13, 20)]
    assert comp8.components[0].bounds == Region(x=10, y=20, width=2, height=3)
    assert comp8.truncated is False

    # Add a diagonal-only pixel attached to the stem to verify 4- vs 8-connectivity.
    pixels[14] = stem  # (2, 3), diagonal to (1, 2)
    diag_grid = PixelGrid(Region(x=10, y=20, width=4, height=4), bytes(c for px in pixels for c in px))
    assert connected_components(diag_grid, 8, 10).count == 2
    assert connected_components(diag_grid, 4, 10).count == 3

    summary_only = connected_components(grid, 8, 0)
    assert summary_only.count == 2 and summary_only.largest_area == 4
    assert summary_only.single_pixel_count == 1 and summary_only.single_pixel_samples == []
    assert summary_only.components == [] and summary_only.truncated is True


@pytest.mark.parametrize("limit", [0, 4, 128])
def test_component_ranking_counts_every_island_and_keeps_largest_in_scan_order(limit):
    clear, ink = bytes(4), bytes((50, 30, 20, 128))
    checker = ((ink + clear) * 16 + (clear + ink) * 16) * 8
    rgba = checker + clear * 32 + ink * 32
    grid = PixelGrid(Region(x=-8, y=10, width=32, height=18), rgba)
    report = connected_components(grid, 4, limit)
    assert (report.count, report.single_pixel_count, report.largest_area) == (257, 256, 32)
    positions = [(x - 8, y + 10) for y in range(16) for x in range(32) if (x + y) % 2 == 0]
    assert report.single_pixel_samples == positions[:limit]
    assert [c.sample for c in report.components] == [(-8, 27), *positions][:limit]
    assert report.truncated
    assert connected_components(grid, 8, limit).count == 2


def test_relative_seam_baseline_and_srgb_luminance_metrics():
    # High-contrast seamless alternating checkerboard tile: seam delta equals interior neighbor delta (ratio ~ 1.0).
    light, dark = (220, 220, 220, 255), (60, 60, 60, 255)
    seamless_rows = [
        [light if (x + y) % 2 == 0 else dark for x in range(4)]
        for y in range(4)
    ]
    seamless = PixelGrid(
        Region(width=4, height=4),
        bytes(c for row in seamless_rows for px in row for c in px),
    )
    seamless_report = seam_values(seamless, 4)
    assert seamless_report.left_right.interior_mean_delta == pytest.approx(160 / 255)
    assert seamless_report.left_right.relative_ratio == pytest.approx(1.0)

    # Smooth horizontal gradient with a hard wrap jump on the left/right seam: high relative ratio (> 2.5).
    grad_rows = [
        [(20 + x * 20, 20 + x * 20, 20 + x * 20, 255) for x in range(4)]
        for _ in range(4)
    ]
    # Add one extra worst outlier on row 2 so ranked samples surface row 2 first.
    grad_rows[2][3] = (240, 240, 240, 255)
    broken = PixelGrid(
        Region(width=4, height=4),
        bytes(c for row in grad_rows for px in row for c in px),
    )
    broken_report = seam_values(broken, 2)
    assert broken_report.left_right.relative_ratio is not None and broken_report.left_right.relative_ratio > 2.0
    assert broken_report.left_right.samples[0] == ((0, 2), (3, 2))
    assert broken_report.top_bottom.relative_ratio == 0.0

    # Perceptual sRGB luminance separates green (higher luminance) from blue (lower luminance) at equal HSV V.
    pure_blue, pure_green, clear = (0, 0, 255, 255), (0, 255, 0, 255), (0, 0, 0, 0)
    lum_grid = PixelGrid(Region(x=2, y=3, width=3, height=1), bytes(pure_blue + pure_green + clear))
    lum = luminance_values(lum_grid, 8)
    assert lum.metric == "srgb_relative_luminance"
    assert lum.visible_pixels == 2 and lum.unique_colors == 2
    assert lum.darkest is not None and lum.darkest.color == "#0000FF" and lum.darkest.sample == (2, 3)
    assert lum.lightest is not None and lum.lightest.color == "#00FF00" and lum.lightest.sample == (3, 3)
    assert lum.luminance_span == pytest.approx(lum.max_luminance - lum.min_luminance)
    assert lum.darkest.luminance < 0.1 and lum.lightest.luminance > 0.7

    empty_lum = luminance_values(PixelGrid(Region(width=2, height=1), bytes(clear + clear)), 4)
    assert empty_lum.visible_pixels == 0 and empty_lum.mean_luminance is None and empty_lum.darkest is None


def test_color_ramp_cool_shadows_and_endpoint_contrast():
    cream = payload(run(palette.generate_color_ramp("#F4E6D6", steps=5)))
    assert len(cream) == 5 and cream[2] == "#F4E6D6"
    assert cream[3] != cream[4] and cream[3] != "#FFFFFF"
    _, sg, sb = (int(cream[0][i:i + 2], 16) for i in (1, 3, 5))
    assert sb >= sg - 8

    white_ramp = payload(run(palette.generate_color_ramp("#FFFFFF", steps=5)))
    assert white_ramp[-1] == "#FFFFFF" and len(set(white_ramp)) == 5
    black_ramp = payload(run(palette.generate_color_ramp("#000000", steps=5)))
    assert black_ramp[0] == "#000000" and len(set(black_ramp)) == 5

    cool = payload(run(palette.generate_color_ramp("#6DC2CA", steps=5, tone_mode="cool_shadow")))
    warm = payload(run(palette.generate_color_ramp("#6DC2CA", steps=5, tone_mode="warm_shadow")))
    assert cool != warm and cool[2] == warm[2] == "#6DC2CA"

    legacy = payload(run(palette.generate_color_ramp(
        "#F4E6D6", steps=5, hue_shift_degrees=22, tone_mode="linear", preserve_endpoint_contrast=False,
    )))
    assert legacy[3] == legacy[4] == "#FFFFFF"


def test_path_traversal_pixel_xy_workspace_precedence_and_native_binary_guard(tmp_path, monkeypatch):
    assert commands.reject_traversal("../escape.aseprite") is not None
    assert commands.reject_traversal(r"sub\..\escape.aseprite") is not None
    assert commands.reject_traversal("foo..bar.aseprite") is None

    preferred, legacy = tmp_path / "preferred", tmp_path / "legacy"
    preferred.mkdir()
    legacy.mkdir()
    monkeypatch.delenv("ASEPRITE_MCP_WORKSPACE", raising=False)
    monkeypatch.delenv("ASERITE_MCP_WORKSPACE", raising=False)
    with pytest.raises(Exception, match="ABSOLUTE"):
        editing.new_project_path("rel/item.aseprite")

    monkeypatch.setenv("ASERITE_MCP_WORKSPACE", str(legacy))
    assert Path(editing.new_project_path("sub/legacy_item.aseprite")) == legacy / "sub" / "legacy_item.aseprite"
    monkeypatch.setenv("ASEPRITE_MCP_WORKSPACE", str(preferred))
    assert Path(editing.new_project_path("sub/new_item")) == preferred / "sub" / "new_item.aseprite"

    with pytest.raises(pytest.fail.Exception, match="require a working Aseprite binary"):
        verify_aseprite_binary(str(tmp_path / "missing-aseprite-exe"))


def test_cross_rectangle_readbacks_preserve_distinct_colors_via_local_or_extended_palette():
    red_map = encode_sprite_map({(0, 0): (255, 0, 0, 255)}, frame_index=1, x=0, y=0, width=1, height=1)
    blue_map = encode_sprite_map({(0, 0): (0, 0, 255, 255)}, frame_index=1, x=2, y=0, width=1, height=1)
    assert red_map["rows"] == blue_map["rows"] == ["0"]
    assert red_map["palette"]["0"] != blue_map["palette"]["0"]

    _, local_op = sprite_map._compile_sprite_maps(
        map_edits([
            {"layer_name": "base", "frame_index": 1, "x": 0, "y": 0, "rows": red_map["rows"], "palette": red_map["palette"]},
            {"layer_name": "base", "frame_index": 1, "x": 2, "y": 0, "rows": blue_map["rows"], "palette": blue_map["palette"]},
        ]),
        palette=None,
        sync_palette=False,
    )
    assert local_op["edits"][0]["pixels"] == [[0, 0, 255, 0, 0, 255]]
    assert local_op["edits"][1]["pixels"] == [[2, 0, 0, 0, 255, 255]]

    extended = encode_sprite_map(
        {(0, 0): (0, 0, 255, 255)}, frame_index=1, x=2, y=0, width=1, height=1, palette=red_map["palette"],
    )
    assert extended["rows"] != red_map["rows"]
    _, shared_op = sprite_map._compile_sprite_maps(
        map_edits([
            {"layer_name": "base", "frame_index": 1, "x": 0, "y": 0, "rows": red_map["rows"]},
            {"layer_name": "base", "frame_index": 1, "x": 2, "y": 0, "rows": extended["rows"]},
        ]),
        palette=extended["palette"],
        sync_palette=False,
    )
    assert shared_op["edits"][0]["pixels"] == [[0, 0, 255, 0, 0, 255]]
    assert shared_op["edits"][1]["pixels"] == [[2, 0, 0, 0, 255, 255]]


def _heading_anchors(markdown: str) -> set[str]:
    anchors: set[str] = set()
    seen: dict[str, int] = {}
    for heading in re.findall(r"(?m)^#{1,6}\s+(.+?)\s*$", markdown):
        slug = re.sub(r"[^\w\s-]", "", heading.strip().lower()).replace(" ", "-")
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        anchors.add(slug if count == 0 else f"{slug}-{count}")
    return anchors


def _assert_relative_markdown_links(document: Path, *, scope_prefix: str | None = None) -> None:
    text = document.read_text(encoding="utf-8")
    for destination in re.findall(r"\]\(([^\s)]+)\)", text):
        link = urlsplit(destination)
        if link.scheme or link.netloc:
            continue
        if scope_prefix is not None and not link.path.startswith(scope_prefix):
            continue
        target = (document.parent / unquote(link.path)).resolve() if link.path else document.resolve()
        assert target.is_file(), f"Broken link in {document.name}: {destination}"
        if link.fragment:
            anchors = _heading_anchors(target.read_text(encoding="utf-8"))
            assert unquote(link.fragment) in anchors, f"Broken anchor in {document.name}: {destination}"


def test_companion_skill_entrypoint_and_reference_links():
    root = Path(__file__).resolve().parents[2]
    assert not (root / "SKILL.md").exists()
    skill = root / "skills" / "aseprite-mcp-use" / "SKILL.md"
    assert skill.is_file()
    skill_text = skill.read_text(encoding="utf-8")
    assert skill_text.startswith("---\n")
    frontmatter = skill_text.split("---\n", 2)[1]
    name_match = re.search(r"(?m)^name:\s*(.+)$", frontmatter)
    desc_match = re.search(r"(?m)^description:\s*(.+)$", frontmatter)
    assert name_match and name_match.group(1).strip() == skill.parent.name
    assert desc_match and 0 < len(desc_match.group(1).strip()) <= 1024

    references_dir = skill.parent / "references"
    expected_references = {
        "references/pixel-art-craft.md",
        "references/atlas-and-ui-migration.md",
        "references/animation-and-spritesheets.md",
        "references/static-delivery.md",
        "references/minecraft/pixel-art.md",
        "references/minecraft/items-and-gui.md",
        "references/minecraft/blocks-and-plants.md",
        "references/minecraft/models-and-uvs.md",
    }
    actual_references = {
        path.relative_to(skill.parent).as_posix()
        for path in references_dir.rglob("*.md")
    }
    assert actual_references == expected_references

    for reference in expected_references:
        assert f"]({reference})" in skill_text
        _assert_relative_markdown_links(skill.parent / reference)
    _assert_relative_markdown_links(skill)
    _assert_relative_markdown_links(root / "README.md", scope_prefix="skills/aseprite-mcp-use/")
    _assert_relative_markdown_links(root / "docs" / "README.md", scope_prefix="../skills/aseprite-mcp-use/")


def test_fonts_resolve_bare_filename_and_suggest_closest(tmp_path, monkeypatch):
    from aseprite_mcp.core import fonts

    font_dir = tmp_path / "sys_fonts"
    font_dir.mkdir()
    sample = font_dir / "SampleCJK.ttc"
    sample.write_bytes(b"placeholder")
    other = font_dir / "MonoPixel.ttf"
    other.write_bytes(b"placeholder")

    monkeypatch.setattr(fonts, "FONT_DIR", str(tmp_path / "no_user_fonts"))
    monkeypatch.setattr(fonts, "_SYSTEM_FONT_DIRS", (str(font_dir),))
    monkeypatch.delenv("WINDIR", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    fonts.clear_cache()
    try:
        resolved = fonts.load_font("samplecjk.ttc")
        assert isinstance(resolved, fonts.TrueTypeFont)
        assert Path(resolved.path) == sample

        by_stem = fonts.load_font("MonoPixel")
        assert Path(by_stem.path) == other

        with pytest.raises(fonts.FontError) as exc:
            fonts.load_font("SampleCJL.ttc")
        assert str(sample) in str(exc.value)
    finally:
        fonts.clear_cache()


def test_draw_sprite_maps_shared_frame_index_and_consolidated_missing_error(tmp_path):
    dummy = tmp_path / "dummy.aseprite"
    dummy.write_bytes(b"placeholder")

    first_frame, compiled = sprite_map._compile_sprite_maps(
        map_edits([
            {"layer_name": "base", "rows": ["A"]},
            {"layer_name": "shade", "frame_index": 3, "rows": ["A"]},
        ]),
        palette={"A": "#112233"},
        sync_palette=False,
        default_frame_index=2,
    )
    assert first_frame == 2
    assert [edit["frame"] for edit in compiled["edits"]] == [2, 3]

    err = failure(sprite_map.draw_sprite_maps(
        filename=str(dummy),
        palette={"A": "#112233"},
        maps=map_edits([{"layer_name": "base", "rows": ["A"]} for _ in range(12)]),
    ))
    assert "Missing frame_index for 12 map(s)" in err
    assert "+4 more" in err
