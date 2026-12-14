"""Pure domain tests for grid diagnostics, pixel metrics, color ramps, path rules, and catalog integrity."""

from importlib import import_module
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

from jsonschema import Draft202012Validator, validate
import pytest

from aseprite_mcp import create_server
from aseprite_mcp.core import commands, editing
from aseprite_mcp.core.concurrency import ResourceLockManager
from aseprite_mcp.core.contracts import ContractTool, Region, SpriteLayerRule
from aseprite_mcp.core.pixel_metrics import (
    PixelGrid, SymmetryAxis, alpha_counts, isolated_pixels, outline_values, seam_values, symmetry_values,
)
from aseprite_mcp.core.sprite_grid import compile_layered_sprite
from aseprite_mcp.tool_catalog import TOOL_CATALOG
from aseprite_mcp.tool_discovery import create_discovery_tools
from aseprite_mcp.tools import palette, sprite_map
from support import failure, payload, run, verify_aseprite_binary

pytestmark = pytest.mark.unit


def test_batch_grid_diagnostics_aggregate_errors_majority_width_and_long_excerpts(tmp_path):
    dummy_project = tmp_path / "dummy.aseprite"
    dummy_project.write_bytes(b"placeholder")

    err = failure(sprite_map.draw_sprite_maps(
        filename=str(dummy_project),
        palette={"A": "#ff0000", "B": "#00ff00"},
        maps=[
            {"layer_name": "base", "frame_index": 1, "rows": ["AAA", "AAAA", "AAAA", "AAAA"]},
            {"layer_name": "top", "frame_index": 1, "rows": ["AZB", "ABQ"]},
        ],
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
        maps=[{"layer_name": ["base"], "frame_index": 1, "rows": ["A" * 100, "A" * 99]}],
    ))
    assert 'rows[1][75:99] = "' + "A" * 24 + '"' in long_err
    assert "column 99 (first missing cell" in long_err

    mirror_err = failure(sprite_map.draw_sprite_maps(
        filename=str(dummy_project),
        maps=[{"layer_name": "ink", "frame_index": 1, "rows": ["AB"], "palette": {"A": "#f00", "B": "#0f0"}, "mirror_x": True}],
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
    assert commands.parse_pixel_xy({"x": 2, "y": 3}) == (2, 3)
    assert commands.parse_pixel_xy({"x": True, "y": 3}) is None
    assert commands.parse_pixel_xy({"x": "2", "y": 3}) is None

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


def test_in_process_catalog_schema_integrity_and_companion_skill_bundle():
    server = create_server()
    assert server is not None

    lock_manager = ResourceLockManager()
    assembled: dict[str, ContractTool] = {}
    for spec in TOOL_CATALOG.values():
        module = import_module(f"aseprite_mcp.tools.{spec.category}")
        fn = getattr(module, spec.name)
        tool = ContractTool.from_function(
            fn,
            description=f"[{spec.stage.label}] {fn.__doc__}",
            exclusive_arguments=spec.exclusive_arguments,
        )
        assembled[spec.name] = tool
        for schema in (tool.parameters, tool.discovery_output_schema):
            assert schema is not None
            Draft202012Validator.check_schema(schema)
            serialized = json.dumps(schema)
            assert '"$defs"' not in serialized and '"$ref"' not in serialized
        assert tool.parameters["additionalProperties"] is False
        for param_name, field in tool.parameters.get("properties", {}).items():
            assert field.get("description", "").strip(), (spec.name, param_name)
        assert spec.examples
        for example in spec.examples:
            tool.validate_example(example)
            validate(example, tool.parameters)

    discovery_tools = create_discovery_tools(assembled)
    assert {tool.name for tool in discovery_tools} == {"search_tools", "call_tool"}

    root = Path(__file__).resolve().parents[2]
    assert not (root / "SKILL.md").exists()
    skill = root / "skills" / "aseprite-mcp-use" / "SKILL.md"
    assert skill.is_file()
    skill_text = skill.read_text(encoding="utf-8")
    assert skill_text.startswith("---\n")
    frontmatter = skill_text.split("---\n", 2)[1]
    assert "name: aseprite-mcp-use" in frontmatter and "description:" in frontmatter
    required_tools = {spec.name for spec in TOOL_CATALOG.values() if spec.tier == "core"} | {"search_tools", "call_tool"}
    missing_tools = required_tools.difference(re.findall(r"\b\w+\b", skill_text))
    assert not missing_tools, f"Tools missing from {skill.name}: {', '.join(sorted(missing_tools))}"

    for reference in (
        "references/pixel-art-craft.md",
        "references/animation-and-spritesheets.md",
        "references/minecraft-textures.md",
    ):
        assert f"]({reference})" in skill_text
        reference_path = skill.parent / reference
        assert reference_path.is_file()
        reference_text = reference_path.read_text(encoding="utf-8")
        for destination in re.findall(r"\]\(([^\s)]+)\)", reference_text):
            link = urlsplit(destination)
            if link.scheme or link.netloc or not link.path:
                continue
            assert (reference_path.parent / unquote(link.path)).is_file(), f"Broken link in {reference}: {destination}"
