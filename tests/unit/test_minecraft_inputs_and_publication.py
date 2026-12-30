"""Minecraft actual inputs, content-addressed caches and preview publication rules."""

import asyncio
import json
import os
from pathlib import Path
import threading

from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image
import pytest

from aseprite_mcp.core.concurrency import resource_locks
from aseprite_mcp.core.contracts import Region
from aseprite_mcp.core.file_publication import check_paths, input_file, observe_target
from aseprite_mcp.core.minecraft.custom_block import TextureSlotBinding, box_model_slots
from aseprite_mcp.core.minecraft.model_loader import load_model_json_plan
from aseprite_mcp.core.minecraft.model_project import (
    plan_model_project, plan_model_project_update,
)
from aseprite_mcp.core.minecraft.model_spec import EmbeddedModelSpec, ModelRequest, NativeProjectState, ResolvedModel
from aseprite_mcp.core.minecraft.model_textures import Sample, load_model, read_static_png
from aseprite_mcp.tools import review
from aseprite_mcp.tools.review import (
    review_minecraft_model, review_minecraft_plant,
)
from support import run

pytestmark = pytest.mark.unit


def _write_json(path: Path, body: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


def _write_png(path: Path, color: tuple[int, int, int, int], size: tuple[int, int] = (16, 16)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", size, color).save(path)
    return path


def _resolve(request: ModelRequest, embedded: EmbeddedModelSpec | None = None, *, textures=None):
    async def prepare(locks):
        return request.resolve(locks, embedded, textures=textures)

    async def go():
        async with resource_locks.prepare(prepare) as resolved:
            return resolved

    return run(go())


def _plan(model_path: Path, version: str = "1.21.1"):
    async def prepare(locks):
        return load_model_json_plan(locks, str(model_path), minecraft_version=version)

    async def go():
        async with resource_locks.prepare(prepare) as plan:
            return plan

    return run(go())


def _paths(inputs) -> set[Path]:
    return {Path(item.path).resolve() for item in inputs}


def test_cancel_during_model_render_discards_completed_pages(tmp_path, monkeypatch):
    texture = _write_png(tmp_path / "glass.png", (28, 67, 120, 128))
    target = tmp_path / "preview.png"
    render = review.render_model_pages
    release = threading.Event()
    finished = threading.Event()

    async def cancel_while_rendering():
        loop = asyncio.get_running_loop()
        started = asyncio.Event()

        def held_render(*args, **kwargs):
            loop.call_soon_threadsafe(started.set)
            assert release.wait(timeout=5), "model rendering blocked the event loop"
            pages = render(*args, **kwargs)
            finished.set()
            return pages

        monkeypatch.setattr(review, "render_model_pages", held_render)
        task = asyncio.create_task(review_minecraft_model(
            filename=str(texture), panel_size=48, save_preview_to=str(target),
        ))
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            release.set()

    run(cancel_while_rendering())
    assert finished.is_set()
    assert not target.exists()


def test_model_json_chain_and_sampled_pack_pngs_are_actual_inputs(tmp_path):
    pack = tmp_path / "pack"
    parent = _write_json(pack / "assets/demo/models/block/base.json", {
        "parent": "minecraft:block/cube_all",
        "textures": {"all": "demo:block/crate"},
    })
    child = _write_json(pack / "assets/demo/models/block/child.json", {
        "parent": "demo:block/base",
        "textures": {"all": "demo:block/crate"},
    })
    texture = _write_png(pack / "assets/demo/textures/block/crate.png", (10, 20, 30, 255))
    resolved = _resolve(ModelRequest(model_path=str(child)))
    assert _paths(resolved.inputs) == {parent.resolve(), child.resolve()}
    source = run(load_model(resolved))
    assert _paths(source.inputs) == {parent.resolve(), child.resolve(), texture.resolve()}
    assert {item.role for item in source.inputs} >= {"model[0]", "model[1]", "pack_texture[all]"}


def test_native_slice_does_not_count_unused_pack_target_as_an_input(tmp_path, monkeypatch):
    pack = tmp_path / "pack"
    model = _write_json(pack / "assets/demo/models/block/crate.json", {
        "parent": "minecraft:block/cube_all",
        "textures": {"all": "demo:block/crate"},
    })
    pack_png = _write_png(pack / "assets/demo/textures/block/crate.png", (1, 2, 3, 255))
    project = tmp_path / "model.aseprite"
    project.write_bytes(b"project")
    resolved = ResolvedModel(
        _plan(model), None, None, ModelRequest(), str(project), {}, (input_file(project, "filename"),),
    )

    async def fake_native_samples(filename, bindings, *, optional_slots=frozenset()):
        return [Sample(name="all", found=True, slice_name="atlas", region=Region(width=2, height=2))], {
            "all": Image.new("RGBA", (2, 2), (9, 8, 7, 255)),
        }

    monkeypatch.setattr("aseprite_mcp.core.minecraft.model_textures._native_samples", fake_native_samples)
    source = run(load_model(resolved))
    slot = source.report.slots["all"]
    assert slot.source == "native"
    assert slot.texture_file == str(pack_png)
    assert _paths(source.inputs) == {project.resolve()}
    check_paths(source.inputs, [observe_target(pack_png, "save_preview_to")])
    with pytest.raises(ToolError, match="Publication requires distinct paths"):
        check_paths(source.inputs, [observe_target(project, "save_preview_to")])


def test_model_json_and_png_cache_follow_current_content_digest(tmp_path):
    model = tmp_path / "model.json"
    body = {
        "textures": {"all": "demo:block/crate"},
        "elements": [{"from": [0, 0, 0], "to": [16, 16, 8],
                      "faces": {"north": {"texture": "#all", "uv": [0, 0, 4, 4]}}}],
    }
    model.write_text(json.dumps(body), encoding="utf-8")
    before = model.stat()
    first = _plan(model)
    assert first.elements[0].faces[0].uv == (0, 0, 4, 4)
    body["elements"][0]["faces"]["north"]["uv"] = [0, 0, 8, 8]
    model.write_text(json.dumps(body), encoding="utf-8")
    assert model.stat().st_size == before.st_size
    os.utime(model, ns=(before.st_atime_ns, before.st_mtime_ns))
    second = _plan(model)
    assert second.elements[0].faces[0].uv == (0, 0, 8, 8)

    png = tmp_path / "tile.png"
    Image.new("RGBA", (2, 2), (255, 0, 0, 255)).save(png, format="PNG", compress_level=0)
    png_before = png.stat()
    cond1, image1 = read_static_png(png, "textures[all].png_path")
    assert image1.getpixel((0, 0)) == (255, 0, 0, 255)
    Image.new("RGBA", (2, 2), (0, 0, 255, 255)).save(png, format="PNG", compress_level=0)
    assert png.stat().st_size == png_before.st_size
    os.utime(png, ns=(png_before.st_atime_ns, png_before.st_mtime_ns))
    cond2, image2 = read_static_png(png, "textures[all].png_path")
    assert image2.getpixel((0, 0)) == (0, 0, 255, 255)
    assert cond1.version.digest != cond2.version.digest


def test_repeated_png_input_across_slots_is_allowed(tmp_path):
    png = _write_png(tmp_path / "shared.png", (40, 50, 60, 255), (4, 4))
    textures = {slot: TextureSlotBinding(png_path=str(png)) for slot in box_model_slots("cube", None)}
    embedded = EmbeddedModelSpec(source_kind="preset", preset="cube", minecraft_version="1.21.1")
    resolved = _resolve(ModelRequest(), embedded, textures=textures)
    source = run(load_model(resolved))
    assert len(source.inputs) == len(textures)
    assert _paths(source.inputs) == {png.resolve()}
    output = tmp_path / "preview.png"
    check_paths(source.inputs, [observe_target(output, "save_preview_to")])


def test_plant_ground_hardlink_conflict_rejects_before_any_publish(tmp_path):
    source = _write_png(tmp_path / "plant.png", (20, 180, 20, 255), (16, 16))
    root = tmp_path / "resources"
    top = _write_png(root / "assets/minecraft/textures/block/grass_block_top.png", (80, 140, 60, 255))
    side = _write_png(root / "assets/minecraft/textures/block/grass_block_side.png", (120, 90, 60, 255))
    target = tmp_path / "saved.png"
    os.link(side, target)
    original = target.read_bytes()
    with pytest.raises(ToolError, match="Publication requires distinct paths"):
        run(review_minecraft_plant(
            filename=str(source), model_templates=["cross"], views=["isometric"],
            ground="grass_block", resource_root=str(root), save_preview_to=str(target),
        ))
    assert target.read_bytes() == original == side.read_bytes()
    assert top.is_file()


def test_plant_last_page_conflict_writes_no_earlier_pages(tmp_path):
    source = _write_png(tmp_path / "out-cluster.png", (20, 180, 20, 255), (16, 16))
    original = source.read_bytes()
    target = tmp_path / "out.png"
    with pytest.raises(ToolError, match="Publication requires distinct paths"):
        run(review_minecraft_plant(
            filename=str(source), model_templates=["cross"], views=["isometric"],
            ground="none", cluster=True, save_preview_to=str(target),
        ))
    assert not target.exists()
    assert source.read_bytes() == original


def test_model_derived_uv_page_conflict_writes_no_earlier_pages(tmp_path):
    pack = tmp_path / "pack"
    model = _write_json(pack / "assets/demo/models/block/crate.json", {
        "parent": "minecraft:block/cube_all",
        "textures": {"all": "demo:block/out-uv"},
    })
    texture = _write_png(pack / "assets/demo/textures/block/out-uv.png", (30, 40, 50, 255), (4, 4))
    original = texture.read_bytes()
    target = texture.with_name("out.png")
    with pytest.raises(ToolError, match="Publication requires distinct paths"):
        run(review_minecraft_model(
            model_path=str(model), uv_overlay=True, save_preview_to=str(target),
        ))
    assert not target.exists()
    assert texture.read_bytes() == original
    with pytest.raises(ToolError, match="Publication requires distinct paths"):
        run(review_minecraft_model(model_path=str(model), save_preview_to=str(texture)))
    assert texture.read_bytes() == original


def test_model_project_inputs_include_model_chain_and_only_imported_pack_pngs(tmp_path):
    pack = tmp_path / "pack"
    parent = _write_json(pack / "assets/demo/models/block/base.json", {
        "parent": "minecraft:block/cube_all",
        "textures": {"all": "demo:block/crate"},
    })
    model = _write_json(pack / "assets/demo/models/block/crate.json", {"parent": "demo:block/base"})
    texture = _write_png(pack / "assets/demo/textures/block/crate.png", (60, 70, 80, 255))
    resolved = _resolve(ModelRequest(model_path=str(model)))
    imported = plan_model_project(
        resolved, texture_size=16, import_existing_textures=True, include_uv_guide=False,
    )
    assert _paths(imported.inputs) == {parent.resolve(), model.resolve(), texture.resolve()}
    skipped = plan_model_project(
        resolved, texture_size=16, import_existing_textures=False, include_uv_guide=False,
    )
    assert _paths(skipped.inputs) == {parent.resolve(), model.resolve()}

    state = NativeProjectState(
        width=16, height=16, frames=1, color_mode="rgb", slices=[], top_layers=[], model_spec=None,
    )
    update = plan_model_project_update(
        state, resolved, texture_size=16, import_existing_textures=True,
        include_uv_guide=None, remove_unused_slots=False,
    )
    assert _paths(update.inputs) == {parent.resolve(), model.resolve(), texture.resolve()}
    assert all(Path(item.path).suffix != ".aseprite" for item in update.inputs)


def test_plant_unused_ground_fallback_is_not_an_input(tmp_path):
    source = _write_png(tmp_path / "plant.png", (20, 180, 20, 255), (16, 16))
    root = tmp_path / "resources"
    moist = _write_png(root / "assets/minecraft/textures/block/farmland_moist.png", (70, 50, 35, 255))
    unused_fallback = _write_png(root / "assets/minecraft/textures/block/farmland.png", (90, 60, 40, 255))
    dirt = _write_png(root / "assets/minecraft/textures/block/dirt.png", (120, 90, 60, 255))
    target = tmp_path / "out.png"
    os.link(unused_fallback, target)
    fallback_bytes = unused_fallback.read_bytes()
    result = run(review_minecraft_plant(
        filename=str(source), model_templates=["crop"], views=["isometric"],
        ground="farmland", resource_root=str(root), save_preview_to=str(target),
    ))
    assert result.data.previews[0].saved_preview_png == str(target)
    assert target.is_file() and target.read_bytes() != fallback_bytes
    assert unused_fallback.read_bytes() == fallback_bytes
    assert moist.is_file() and dirt.is_file()


def test_model_export_rejects_input_texture_collision_before_writing(tmp_path):
    from aseprite_mcp.core.minecraft.custom_block_export import deliver_model
    from aseprite_mcp.core.minecraft.resources import parse_block_id

    root = tmp_path / "root"
    preset = "framed_glass"
    slots = box_model_slots(preset, None)
    textures = {}
    for index, slot in enumerate(slots):
        textures[slot] = TextureSlotBinding(
            png_path=str(_write_png(tmp_path / "inputs" / f"{index}.png", (10 * index, 20, 30, 255), (4, 4))),
        )
    target_texture = root / "assets/demo/textures/block/block/test_frame.png"
    target_texture.parent.mkdir(parents=True)
    target_texture.write_bytes((tmp_path / "inputs" / "0.png").read_bytes())
    original = target_texture.read_bytes()
    textures["frame"] = TextureSlotBinding(png_path=str(target_texture))
    with pytest.raises(ToolError, match="Publication requires distinct paths"):
        run(deliver_model(
            "", ModelRequest(preset=preset), parse_block_id("demo:block/test"), root,
            textures=textures, mod_loader="vanilla", blockstate="default", dry_run=False,
            overwrite="textures", png_encoding="default",
        ))
    assert target_texture.read_bytes() == original
    assert not (root / "assets/demo/models/block/block/test.json").exists()
    assert not (root / "assets/demo/blockstates/block/test.json").exists()


def test_session_only_sheets_do_not_observe_a_persistent_target(tmp_path, monkeypatch):
    monkeypatch.setattr(review, "get_review_directory", lambda: str(tmp_path))
    pages = [Image.new("RGBA", (3, 2), color) for color in ("red", "blue")]
    saved, encoded = run(review._publish_sheets(pages, [None, None], [], None))
    for sheet, content in zip(saved, encoded, strict=True):
        assert sheet.saved_preview_png is None
        assert Path(sheet.preview_png).read_bytes() == content


@pytest.mark.parametrize("drift", [False, True])
def test_plant_discovery_rebinds_first_page_but_render_does_not(tmp_path, monkeypatch, drift):
    plant = _write_png(tmp_path / "sprout.png", (40, 220, 75, 255))
    target = tmp_path / "overview.png"
    target.write_bytes(b"initial")
    reservation = tmp_path / "additional"
    attempts = []
    renders = []
    render = review.render_plant_review_sheets

    def discover(locks, resource_root):
        attempts.append(target.read_bytes())
        if len(attempts) == 1:
            target.write_bytes(b"during discovery")
            locks.reserve(reads=[reservation])
            locks.reserve(writes=[reservation])
        return None

    def render_once(*args, **kwargs):
        renders.append(True)
        pages = render(*args, **kwargs)
        if drift:
            target.write_bytes(b"during render")
        return pages

    monkeypatch.setattr(review, "_resolve_resource_root", discover)
    monkeypatch.setattr(review, "render_plant_review_sheets", render_once)
    job = review_minecraft_plant(
        filename=str(plant), model_templates=["cross"], views=["front"], ground="none",
        cluster=True, save_preview_to=str(target),
    )
    last = tmp_path / "overview-cluster.png"
    if drift:
        with pytest.raises(ToolError, match="page 1.*changed"):
            run(job)
        assert target.read_bytes() == b"during render" and not last.exists()
    else:
        run(job)
        assert target.read_bytes().startswith(b"\x89PNG") and last.is_file()
    assert attempts == [b"initial", b"during discovery"]
    assert renders == [True]
