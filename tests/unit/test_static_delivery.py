"""Publication stages changed targets only."""

import asyncio
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image
import pytest

from aseprite_mcp import create_server
from aseprite_mcp.core import state
from aseprite_mcp.core.commands import AsepriteCommand
from aseprite_mcp.core.concurrency import path_locks, resource_locks
from aseprite_mcp.core.minecraft import plant as plant_source, plant_export
from aseprite_mcp.core.minecraft.resources import GuiSpriteTarget
from aseprite_mcp.core.static_delivery import StaticDelivery, Texture
from aseprite_mcp.tools import export
from support import run

pytestmark = pytest.mark.unit


async def _publish(root, textures, *, dry_run, overwrite):
    async def prepare(locks):
        return StaticDelivery(locks, root, [texture.target for texture in textures], dry_run=dry_run)

    async with resource_locks.prepare(prepare) as delivery:
        return delivery.publish(
            str(root / "source.aseprite"), [texture.image for texture in textures],
            overwrite=overwrite, png_encoding="indexed",
        )


def test_preflight_and_publication_preserve_unchanged_png_bytes(tmp_path):
    unchanged = Texture(tmp_path / "a.png", Image.new("RGBA", (2, 1), (12, 34, 56, 0)))
    changed = Texture(tmp_path / "b.png", Image.new("RGBA", (2, 1), "blue"))
    unchanged.image.save(unchanged.target, compress_level=0)
    unchanged.image.save(changed.target, compress_level=0)
    before = unchanged.target.read_bytes()

    def publish(items, dry=False, overwrite="none"):
        return run(_publish(tmp_path, items, dry_run=dry, overwrite=overwrite))

    plan = publish([unchanged, changed], dry=True)
    assert [item.status for item in plan.changes] == ["unchanged", "conflict"]
    with pytest.raises(ToolError, match="Existing pixels differ"):
        publish([unchanged, changed])
    assert publish([unchanged]).files == []
    assert changed.target.read_bytes() == before
    published = publish([unchanged, changed], overwrite="textures")
    assert published.files == [str(changed.target)]
    assert unchanged.target.read_bytes() == before
    with Image.open(changed.target) as decoded:
        assert decoded.mode == "P"
        assert decoded.convert("RGBA").tobytes() == changed.image.tobytes()


def test_indexed_reexport_preserves_the_published_file(tmp_path):
    image = Image.new("RGBA", (2, 1), (12, 34, 56, 0))
    image.putpixel((1, 0), (12, 34, 56, 1))
    texture = Texture(tmp_path / "cutout.png", image)

    def publish(dry_run):
        return run(_publish(tmp_path, [texture], dry_run=dry_run, overwrite="textures"))

    publish(False)
    before = texture.target.read_bytes()
    image.putpixel((0, 0), (90, 80, 70, 0))
    assert publish(True).changes[0].status == "unchanged"
    assert publish(False).files == []
    image.putpixel((1, 0), (13, 34, 56, 1))
    assert publish(True).changes[0].status == "modified"
    assert texture.target.read_bytes() == before


@pytest.mark.parametrize("dry_run", [True, False])
def test_unchanged_png_still_requires_indexed_capacity(tmp_path, dry_run):
    image = Image.new("RGBA", (257, 1))
    image.putdata([(x % 256, x // 256, 0, 255) for x in range(257)])
    texture = Texture(tmp_path / "many.png", image)
    image.save(texture.target)
    before = texture.target.read_bytes()
    with pytest.raises(ToolError, match="256-entry"):
        run(_publish(tmp_path, [texture], dry_run=dry_run, overwrite="textures"))
    assert texture.target.read_bytes() == before


@pytest.mark.parametrize("kind", ["block", "model", "plant", "frame", "slice", "gui"])
def test_known_output_contention_precedes_native_sampling_and_anchor(tmp_path, monkeypatch, kind):
    source = tmp_path / "untouched.aseprite"
    source.touch()
    root = tmp_path / "out"
    blocked = root / "assets/example/textures/block/mint.png"
    args = dict(filename=str(source), output_directory=str(root))
    if kind == "frame":
        blocked = root / "mint_1.png.mcmeta"
        delivery = export.export_static_textures(**args, frame_index=1, filename_pattern="mint_{frame_index}.png")
    elif kind == "block":
        delivery = export.export_minecraft_block(**args, template="cube_all", block_id="example:mint")
    elif kind == "model":
        delivery = export.export_minecraft_model(**args, preset="slab", block_id="example:mint")
    elif kind == "plant":
        delivery = export.export_minecraft_plant(**args, frame_index=1, model_template="cross", block_id="example:mint")
    elif kind == "slice":
        blocked = root / "last.png"
        delivery = export.export_slices_to_minecraft(**args, slice_names=["mint", "last"])
    else:
        blocked = root / "widget/button.png.mcmeta"
        target = GuiSpriteTarget(slice_name="BTN", resource_path="widget/button")
        delivery = export.export_minecraft_gui_sprites(**args, targets=[target])

    async def unexpected_batch(*args, **kwargs):
        pytest.fail("Aseprite must not run before known targets are available")

    monkeypatch.setattr(AsepriteCommand, "run_command", unexpected_batch)

    async def scenario():
        async with resource_locks.acquire(path_locks(writes=[blocked])):
            task = asyncio.create_task(delivery)
            await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert state.get_active_file() is None
        assert not root.exists()

    run(scenario())


@pytest.mark.parametrize("plant", [True, False])
@pytest.mark.parametrize("tag_name", ["growth", ""])
def test_timeline_targets_wait_before_sampling_and_use_current_metadata(tmp_path, monkeypatch, plant, tag_name):
    source = tmp_path / "z.aseprite"
    source.touch()
    root = tmp_path / "out"
    blocked = root / ("assets/example/models/block/mint_stage1.json" if plant else "mint_1.png")
    frames = [2, 3] if tag_name else [1, 2, 3]
    samples = []

    async def info(filename):
        assert filename == str(source)
        end = frames[-1]
        return {"frames": end, "tags": [{"name": "growth", "from": 2, "to": end, "direction": "reverse"}]}

    async def sample(filename, *, frame_indices=None, **kwargs):
        assert filename == str(source)
        samples.append(filename)
        if frame_indices is not None:
            assert frame_indices == frames
        return frames, [Image.new("RGBA", (2, 2), "blue") for _ in frames]

    monkeypatch.setattr(plant_export, "read_sprite_info", info)
    monkeypatch.setattr(export, "read_sprite_info", info)
    monkeypatch.setattr(plant_source, "composite_frames", sample)
    monkeypatch.setattr(export, "composite_frames", sample)
    args = dict(filename=str(source), tag_name=tag_name, output_directory=str(root))
    if plant:
        delivery = export.export_minecraft_plant(**args, model_template="crop", block_id="example:mint")
    else:
        delivery = export.export_static_textures(**args, filename_pattern="mint_{stage_index}.png")

    async def scenario():
        extra = root / (f"assets/example/textures/block/mint_stage{len(frames)}.png" if plant else f"mint_{len(frames)}.png")
        async with asyncio.timeout(2):
            async with resource_locks.acquire(path_locks(reads=[extra])):
                async with resource_locks.acquire(path_locks(reads=[blocked])):
                    task = asyncio.create_task(delivery)
                    await asyncio.sleep(0)
                    assert not task.done() and not samples and not root.exists()
                    assert state.get_active_file() is None
                    async with resource_locks.acquire(path_locks(writes=[source])):
                        frames.append(4)
                await asyncio.sleep(0)
                assert not task.done() and not samples and not root.exists()
            receipt = (await task).data
        assert extra.is_file()
        assert samples == [str(source)]
        assert state.get_active_file() == str(source)
        selections = receipt.stages if plant else receipt.textures
        assert [entry.frame_index for entry in selections] == frames
        assert blocked.is_file() and all(Path(path).is_file() for path in receipt.files)

    run(scenario())


@pytest.mark.parametrize("dry_run,emit_mcmeta", [(True, "always"), (False, "auto"), (False, "always")])
def test_sidecar_readers_only_block_metadata_writes(tmp_path, monkeypatch, dry_run, emit_mcmeta):
    source = tmp_path / "tile.aseprite"
    source.touch()
    png = tmp_path / "tile.png"
    sidecar = tmp_path / "tile.png.mcmeta"
    samples = []

    async def sample(filename, names):
        samples.append(filename)
        return names, [Image.new("RGBA", (2, 2), "blue")]

    monkeypatch.setattr(export, "_slice_images", sample)

    async def scenario():
        reads = [sidecar, png] if dry_run else [sidecar]
        writes_metadata = not dry_run and emit_mcmeta == "always"
        async with asyncio.timeout(2):
            async with resource_locks.acquire(path_locks(reads=reads)):
                task = asyncio.create_task(export.export_slices_to_minecraft(
                    filename=str(source), output_directory=str(tmp_path), slice_names=["tile"],
                    emit_mcmeta=emit_mcmeta, dry_run=dry_run,
                ))
                if writes_metadata:
                    await asyncio.sleep(0)
                    assert not samples and not task.done() and not png.exists()
                else:
                    await task
            await task
        assert samples == [str(source)]
        assert png.exists() == (not dry_run)
        assert sidecar.exists() == writes_metadata

    run(scenario())


def test_direct_call_and_mcp_share_the_same_delivery_locks(tmp_path, monkeypatch):
    source = tmp_path / "source.aseprite"
    source.touch()
    root = tmp_path / "out"
    args = dict(filename=str(source), output_directory=str(root), frame_index=1, filenames=["tile.png"])
    server = create_server()

    async def scenario():
        started = asyncio.Event()
        release = asyncio.Event()
        samples = []

        async def sample(filename, *, frame_indices):
            samples.append(filename)
            started.set()
            await release.wait()
            return frame_indices, [Image.new("RGBA", (1, 1), "green")]

        monkeypatch.setattr(export, "composite_frames", sample)
        async with asyncio.timeout(5):
            first = asyncio.create_task(export.export_static_textures(**args))
            await started.wait()
            second = asyncio.create_task(server.call_tool("call_tool", {
                "name": "export_static_textures", "arguments": args,
            }))
            await asyncio.sleep(0)
            assert samples == [str(source)] and not root.exists()
            release.set()
            assert (await first).data.changes[0].status == "created"
            result = await second
            assert result.structured_content["data"]["changes"][0]["status"] == "unchanged"
            assert samples == [str(source), str(source)]

    run(scenario())
