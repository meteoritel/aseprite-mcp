"""Unit tests for Minecraft plant version maps, update script, 3D rendering, export planning, and locks."""

from __future__ import annotations

import asyncio
import importlib.util
import json
from os.path import normcase
from pathlib import Path
import sys

from PIL import Image
from mcp.server.mcpserver.exceptions import ToolError
import pytest

from aseprite_mcp.core.minecraft_plant import (
    LoadedPlantSource,
    PlantStage,
    analyze_stage_pixels,
    build_plant_model,
    build_stage_diagnostics,
    resolve_age_ranges,
)
from aseprite_mcp.core.minecraft_plant_export import plan_plant_export
from aseprite_mcp.core.minecraft_resources import parse_block_id
from aseprite_mcp.core.static_delivery import deliver_static
from aseprite_mcp.core.concurrency import ResourceLockManager, scheduled_resources, ExpandedPlan
from aseprite_mcp.core.minecraft_plant_render import (
    render_plant_review_sheets,
    render_single_plant_view,
)
from aseprite_mcp.core.minecraft_version import (
    DEFAULT_MINECRAFT_VERSION,
    list_supported_minecraft_versions,
    load_version_map,
    resolve_minecraft_version,
    resolve_block_version,
)
from aseprite_mcp.core.preview_render import AUTO_PREVIEW_MAX_EDGE, AUTO_PREVIEW_MAX_PIXELS
from aseprite_mcp.tool_catalog import TOOL_CATALOG

pytestmark = pytest.mark.unit


def _load_update_script_module():
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "update_minecraft_versions.py"
    spec = importlib.util.spec_from_file_location("update_minecraft_versions", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _asymmetric_plant_texture(
    *,
    size: int = 16,
    bottom_gap: int = 0,
    with_hole: bool = True,
    with_semi: bool = False,
) -> Image.Image:
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    bottom_y = size - 1 - bottom_gap
    top_y = max(1, bottom_y - (size * 3) // 4)
    mid = size // 2
    # Left half: red, right half: blue, center vertical bar with an optional cutout hole.
    for y in range(top_y, bottom_y + 1):
        for x in range(max(0, mid - 3), min(size, mid + 3)):
            if with_hole and abs(x - mid) <= 1 and abs(y - (top_y + bottom_y) // 2) <= 1:
                continue
            image.putpixel((x, y), (220, 40, 40, 255) if x < mid else (40, 90, 230, 255))
    if with_semi:
        image.putpixel((1, 1), (255, 255, 0, 20))    # alpha < 0.1 -> discarded by cutout
        image.putpixel((2, 1), (0, 255, 180, 128))   # alpha >= 0.1 -> rendered opaque by cutout
    return image


def test_version_map_resolution_and_maintenance_script_offline(tmp_path):
    default_ver = resolve_minecraft_version()
    assert default_ver.version == DEFAULT_MINECRAFT_VERSION == "1.21.1"
    assert default_ver.resource_pack_format == 34
    assert default_ver.profile.parent_models["cross"] == "minecraft:block/cross"
    assert default_ver.profile.parent_models["crop"] == "minecraft:block/crop"

    assert resolve_block_version("1.21.1").block_profile == resolve_block_version("1.20.1").block_profile
    supported = list_supported_minecraft_versions()
    assert "1.20.1" in supported and "1.21.1" in supported and "1.21.4" in supported
    v1201 = resolve_minecraft_version("1.20.1")
    v1214 = resolve_minecraft_version("1.21.4")
    assert v1201.resource_pack_format == 15 and v1214.resource_pack_format == 46
    assert v1201.profile == v1214.profile == default_ver.profile

    for bad_version in ("1.19.4", "24w33a", "1.21.1-rc1", "bedrock-1.21"):
        with pytest.raises(ToolError) as exc:
            resolve_minecraft_version(bad_version)
        assert "1.21.1" in str(exc.value) and "1.20.1" in str(exc.value)

    updater = _load_update_script_module()
    existing_path = tmp_path / "minecraft_versions.json"
    existing_path.write_text(
        json.dumps({
            "schema_version": 1,
            "default_version": "1.21.1",
            "min_release_version": "1.20.1",
            "versions": {
                "1.21.1": {"resource_pack_format": 34, "plant_profile": "java_1_20_1", "block_profile": "java_1_21_1"},
            },
        }),
        encoding="utf-8",
    )
    input_path = tmp_path / "releases.json"
    input_path.write_text(
        json.dumps({
            "versions": [
                {"id": "1.19.4", "type": "release", "resource_pack_format": 13},
                {"id": "24w33a", "type": "snapshot", "resource_pack_format": 35},
                {"id": "1.21.1-pre1", "type": "release", "resource_pack_format": 34},
                {"id": "1.21.1", "type": "release", "resource_pack_format": 34},
                {"id": "1.21.4", "type": "release", "pack_version": {"resource": 46, "data": 61}},
                {"id": "1.21.6", "type": "release", "pack_version": {"resource_major": 63, "data_major": 80}},
            ]
        }),
        encoding="utf-8",
    )

    assert updater.main(["--input", str(input_path), "--output", str(existing_path)]) == 0
    loaded_map = load_version_map(existing_path)
    assert set(loaded_map.entries) == {"1.21.1", "1.21.4", "1.21.6"}
    assert loaded_map.entries["1.21.1"].plant_profile == "java_1_20_1"
    assert loaded_map.entries["1.21.1"].block_profile == "java_1_21_1"
    assert loaded_map.entries["1.21.4"].block_profile is None
    assert loaded_map.entries["1.21.4"].resource_pack_format == 46
    assert loaded_map.entries["1.21.4"].plant_profile is None
    assert loaded_map.entries["1.21.6"].resource_pack_format == 63
    assert loaded_map.supported_versions() == ("1.21.1",)

    # Unverified release versions recorded by the script remain blocked until explicitly verified.
    with pytest.raises(ToolError, match="not yet verified"):
        resolve_minecraft_version("1.21.6", version_map=loaded_map)


def test_renderer_distinguishes_uv_cutout_occlusion_ground_pagination_and_cluster(tmp_path):
    version = resolve_minecraft_version("1.21.1")
    cross = build_plant_model("cross", version)
    crop = build_plant_model("crop", version)

    # Asymmetric texture with cutout hole and semi-transparent pixels.
    texture = _asymmetric_plant_texture(with_hole=True, with_semi=True)
    cross_front = render_single_plant_view(texture, cross, "front", cell_size=96, ground_textures=None)
    cross_side = render_single_plant_view(texture, cross, "side", cell_size=96, ground_textures=None)
    crop_front = render_single_plant_view(texture, crop, "front", cell_size=96, ground_textures=None)
    crop_iso = render_single_plant_view(texture, crop, "isometric", cell_size=96, ground_textures=None)

    # Vanilla cross planes are 90-degree rotationally symmetric around Y, so front and side match identically.
    assert cross_front.tobytes() == cross_side.tobytes()
    assert cross_front.tobytes() != crop_front.tobytes()
    assert crop_front.tobytes() != crop_iso.tobytes()

    # Cutout discards alpha=20 (yellow) and draws alpha=128 (mint) opaque without blending.
    cross_colors = {rgba for _, rgba in (cross_front.getcolors(maxcolors=4096) or [])}
    assert (0, 255, 180, 255) in cross_colors
    assert all(r < 250 or g < 250 or b > 10 for r, g, b, _ in cross_colors)

    # Front view of crop shows both closer plane (red on left, blue on right) AND through its hole
    # reveals the mirrored rear plane (blue on left, red on right) — or opposite colors on both sides!
    # Also verify explicit resource_root ground textures visibly replace built-in ground colors.
    resource_root = tmp_path / "unpacked_pack"
    block_dir = resource_root / "assets" / "minecraft" / "textures" / "block"
    block_dir.mkdir(parents=True)
    Image.new("RGBA", (16, 16), (250, 0, 250, 255)).save(block_dir / "grass_block_top.png")
    Image.new("RGBA", (16, 16), (200, 0, 200, 255)).save(block_dir / "grass_block_side.png")

    rgba, metrics = analyze_stage_pixels(texture)
    stage = PlantStage(1, 0, None, texture, rgba, metrics)
    source = LoadedPlantSource("plant.png", "png", 16, None, (stage,), build_stage_diagnostics((stage,)))

    builtin_pages = render_plant_review_sheets(
        source, (cross,), ("isometric",), ground="grass_block", cluster=False,
        cluster_stage=None, resource_root=None, minecraft_version="1.21.1",
    )
    custom_pages = render_plant_review_sheets(
        source, (cross,), ("isometric",), ground="grass_block", cluster=False,
        cluster_stage=None, resource_root=resource_root, minecraft_version="1.21.1",
    )
    custom_colors = {rgba for _, rgba in (custom_pages[0].image.getcolors(maxcolors=65536) or [])}
    assert (250, 0, 250, 255) in custom_colors
    assert builtin_pages[0].image.tobytes() != custom_pages[0].image.tobytes()

    # Missing required texture in explicit resource_root fails fast instead of silently falling back.
    with pytest.raises(ToolError, match="farmland"):
        render_plant_review_sheets(
            source, (crop,), ("isometric",), ground="farmland", cluster=False,
            cluster_stage=None, resource_root=resource_root, minecraft_version="1.21.1",
        )

    # Long growth sequence (12 stages) paginates with uniform cell_size and fits preview budget,
    # while cluster=True produces a separate cluster sheet.
    many_stages = []
    for idx in range(12):
        im = _asymmetric_plant_texture(bottom_gap=max(0, 6 - idx // 2))
        rb, mt = analyze_stage_pixels(im)
        many_stages.append(PlantStage(idx + 1, idx, (idx, idx), im, rb, mt))
    long_source = LoadedPlantSource("long.aseprite", "native", 16, "age", tuple(many_stages), ())
    pages = render_plant_review_sheets(
        long_source, (cross, crop), ("isometric",), ground="auto", cluster=True,
        cluster_stage=many_stages[-1], resource_root=None, minecraft_version="1.21.1",
    )
    overview_pages = [p for p in pages if p.kind == "overview"]
    cluster_pages = [p for p in pages if p.kind == "cluster"]
    assert len(overview_pages) >= 2
    assert len(cluster_pages) == 1
    assert len({p.cell_size for p in overview_pages}) == 1
    assert [idx for p in overview_pages for idx in p.stage_indices] == list(range(12))
    for page in pages:
        assert max(page.image.size) <= AUTO_PREVIEW_MAX_EDGE
        assert page.image.width * page.image.height <= AUTO_PREVIEW_MAX_PIXELS


def test_block_id_age_ranges_sidecar_policy_and_atomic_rollback(tmp_path, monkeypatch):
    parsed = parse_block_id("example:crops/tomato")
    assert parsed.namespace == "example" and parsed.resource_path == "crops/tomato"
    assert parse_block_id("minecraft:wheat").full_id == "minecraft:wheat"

    for bad_id in ("tomato", "Example:tomato", "example:tomato.png", "example:../escape", "example:con", "example:a//b"):
        with pytest.raises(ToolError):
            parse_block_id(bad_id)

    assert resolve_age_ranges([1], None, "age") == (None, [None])
    assert resolve_age_ranges([1, 2], None, "age") == ("age", [(0, 0), (1, 1)])
    assert resolve_age_ranges([5, 6, 7, 8], [[0, 1], [2, 3], [4, 6], [7, 7]], "maturity") == (
        "maturity", [(0, 1), (2, 3), (4, 6), (7, 7)],
    )
    for bad_ranges, message in [
        ([[0, 1]], "must match"),
        ([[2, 1], [2, 3]], "start > end"),
        ([[0, 2], [2, 3]], "overlaps"),
        ([[0, 1], [3, 4]], "gap"),
    ]:
        with pytest.raises(ToolError, match=message):
            resolve_age_ranges([1, 2], bad_ranges, "age")
    with pytest.raises(ToolError, match="growth_property"):
        resolve_age_ranges([1, 2], None, "Age!")

    # Sidecar conflict stops export with plant-specific advice (never mentions emit_mcmeta='always').
    version = resolve_minecraft_version("1.21.1")
    model = build_plant_model("cross", version)
    img = _asymmetric_plant_texture()
    rgba, metrics = analyze_stage_pixels(img)
    stage = PlantStage(1, 0, None, img, rgba, metrics)
    source_path = tmp_path / "flower.aseprite"
    source_path.write_bytes(b"placeholder")
    source = LoadedPlantSource(str(source_path), "native", 16, None, (stage,), ())

    out_root = tmp_path / "resources"
    tex_dir = out_root / "assets" / "example" / "textures" / "block"
    tex_dir.mkdir(parents=True)
    sidecar = tex_dir / "poppy.png.mcmeta"
    sidecar.write_text('{"animation": {"frametime": 2}}\n', encoding="utf-8")

    plan = plan_plant_export(source, block_id="example:poppy", output_root=out_root, version=version, model=model)

    def publish(current_plan):
        return asyncio.run(deliver_static(
            source.filename, out_root, current_plan.artifacts(), dry_run=False, overwrite="all",
        ))

    with pytest.raises(ToolError) as exc:
        publish(plan)
    assert "conflicts with existing animation metadata" in str(exc.value)
    assert "emit_mcmeta" not in str(exc.value)
    assert "block_id" in str(exc.value)

    # Non-animation sidecar is allowed and preserved; rollback restores previous files on publish error.
    sidecar.write_text('{"texture": {"blur": false}}\n', encoding="utf-8")
    written = publish(plan).files
    assert len(written) == 3
    assert sidecar.read_text(encoding="utf-8") == '{"texture": {"blur": false}}\n'

    # Overwrite with a failure on the 2nd os.replace -> restores original PNG and model JSON intact.
    original_png = plan.stages[0].texture_file.read_bytes()
    plan.stages[0].model_file.write_text('{"parent":"example:custom"}', encoding="utf-8")
    original_model = plan.stages[0].model_file.read_bytes()
    original_state = plan.blockstate_file.read_bytes()

    import aseprite_mcp.core.file_publication as pub

    real_replace = pub.os.replace
    calls = {"count": 0}

    def fail_on_second(src, dst):
        calls["count"] += 1
        if calls["count"] == 2:
            raise OSError("simulated disk error")
        real_replace(src, dst)

    monkeypatch.setattr(pub.os, "replace", fail_on_second)
    new_img = Image.new("RGBA", (16, 16), (10, 200, 10, 255))
    new_rgba, new_metrics = analyze_stage_pixels(new_img)
    new_source = LoadedPlantSource(str(source_path), "native", 16, None, (PlantStage(1, 0, None, new_img, new_rgba, new_metrics),), ())
    with pytest.raises(ToolError, match="Could not publish export"):
        publish(plan_plant_export(new_source, block_id="example:poppy", output_root=out_root, version=version, model=model))

    assert plan.stages[0].texture_file.read_bytes() == original_png
    assert plan.stages[0].model_file.read_bytes() == original_model
    assert plan.blockstate_file.read_bytes() == original_state


def test_plant_tool_concurrency_lock_plans(tmp_path):
    project = str(tmp_path / "tomato.aseprite")
    preview = str(tmp_path / "preview")
    res_root = str(tmp_path / "pack")
    out_dir = str(tmp_path / "mod_resources")

    review_locks = TOOL_CATALOG["review_minecraft_plant"].resources({
        "filename": project,
        "save_preview_to": preview,
        "resource_root": res_root,
    })
    assert review_locks == sorted([
        (normcase(project), False),
        (normcase(str(Path(preview).with_suffix(".png"))), True),
        (normcase(res_root), False),
    ])

    export_locks = TOOL_CATALOG["export_minecraft_plant"].resources({
        "filename": project,
        "output_directory": out_dir,
        "block_id": "example:crops/tomato",
    })
    assert export_locks == [(normcase(project), False)]

    from aseprite_mcp.core.static_delivery import Texture

    png = Path(out_dir) / "assets" / "example" / "textures" / "block" / "crops" / "tomato.png"

    async def simultaneous_exports():
        manager = ResourceLockManager()
        other = TOOL_CATALOG["export_minecraft_texture"].resources({
            "filename": str(tmp_path / "second.aseprite"), "output_filename": str(png),
        })
        async with manager.acquire(other):
            async with scheduled_resources(manager, export_locks):
                with pytest.raises(ExpandedPlan) as busy:
                    await deliver_static(project, Path(out_dir), [Texture(png, Image.new("RGBA", (1, 1)))],
                                         dry_run=False, overwrite="textures")
                assert (normcase(str(png)), True) in busy.value.plan
                assert (normcase(str(png) + ".mcmeta"), False) in busy.value.plan
                assert not png.exists()

    asyncio.run(simultaneous_exports())
