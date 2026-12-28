"""Concurrency behavior at the resource scheduling interface."""

import asyncio
from pathlib import Path

from PIL import Image
import pytest

from aseprite_mcp.core import state
from aseprite_mcp.core.commands import AsepriteCommand
from aseprite_mcp.core.concurrency import ResourceLockManager, path_locks, resource_locks
from aseprite_mcp.tools import export
from support import run

pytestmark = pytest.mark.unit


def test_same_file_writes_serialize_fifo_and_writer_blocks_later_readers():
    manager = ResourceLockManager()
    events: list[str] = []

    async def scenario():
        r1_entered = asyncio.Event()
        r2_entered = asyncio.Event()
        release_readers = asyncio.Event()
        w1_entered = asyncio.Event()
        release_w1 = asyncio.Event()

        async def reader(label: str, entered: asyncio.Event | None = None, hold: asyncio.Event | None = None):
            async with manager.acquire([("project.aseprite", False)]):
                events.append(f"{label}:enter")
                if entered is not None:
                    entered.set()
                if hold is not None:
                    await hold.wait()
                events.append(f"{label}:exit")

        async def writer(label: str, entered: asyncio.Event | None = None, hold: asyncio.Event | None = None):
            async with manager.acquire([("project.aseprite", True)]):
                events.append(f"{label}:enter")
                if entered is not None:
                    entered.set()
                if hold is not None:
                    await hold.wait()
                events.append(f"{label}:exit")

        t_r1 = asyncio.create_task(reader("r1", r1_entered, release_readers))
        t_r2 = asyncio.create_task(reader("r2", r2_entered, release_readers))
        await r1_entered.wait()
        await r2_entered.wait()
        assert set(events) == {"r1:enter", "r2:enter"}

        t_w1 = asyncio.create_task(writer("w1", w1_entered, release_w1))
        await asyncio.sleep(0)
        t_r3 = asyncio.create_task(reader("r3"))
        t_w2 = asyncio.create_task(writer("w2"))
        await asyncio.sleep(0)
        # Neither w1 nor r3 (queued behind w1) may enter while r1/r2 hold read locks.
        assert "w1:enter" not in events and "r3:enter" not in events

        release_readers.set()
        await t_r1
        await t_r2
        await w1_entered.wait()
        assert events[-1] == "w1:enter"
        assert "r3:enter" not in events and "w2:enter" not in events

        release_w1.set()
        await asyncio.gather(t_w1, t_r3, t_w2)

    run(scenario())
    assert events.index("w1:enter") > events.index("r1:exit")
    assert events.index("w1:enter") > events.index("r2:exit")
    assert events[events.index("w1:enter"):] == [
        "w1:enter", "w1:exit", "r3:enter", "r3:exit", "w2:enter", "w2:exit",
    ]


def test_cross_file_writes_overlap_and_queued_cancellation_wakes_next_waiters():
    manager = ResourceLockManager()

    async def scenario():
        a_ready = asyncio.Event()
        b_ready = asyncio.Event()

        async def write_file(key: str, own: asyncio.Event, peer: asyncio.Event) -> str:
            async with manager.acquire([(key, True)]):
                own.set()
                await asyncio.wait_for(peer.wait(), timeout=1.0)
                return key

        results = await asyncio.gather(
            write_file("a.aseprite", a_ready, b_ready),
            write_file("b.aseprite", b_ready, a_ready),
        )
        assert results == ["a.aseprite", "b.aseprite"]

        # Hold a write lock, queue a writer (cancelled while waiting) followed by two readers.
        holder_entered = asyncio.Event()
        release_holder = asyncio.Event()
        survivors: list[str] = []

        async def hold_write():
            async with manager.acquire([("shared.aseprite", True)]):
                holder_entered.set()
                await release_holder.wait()

        async def doomed_write():
            async with manager.acquire([("shared.aseprite", True)]):
                survivors.append("doomed")

        async def after_cancel_read(name: str):
            async with manager.acquire([("shared.aseprite", False)]):
                survivors.append(name)

        holder = asyncio.create_task(hold_write())
        await holder_entered.wait()
        doomed = asyncio.create_task(doomed_write())
        await asyncio.sleep(0)
        r_a = asyncio.create_task(after_cancel_read("r_a"))
        r_b = asyncio.create_task(after_cancel_read("r_b"))
        await asyncio.sleep(0)

        doomed.cancel()
        with pytest.raises(asyncio.CancelledError):
            await doomed

        release_holder.set()
        await asyncio.gather(holder, r_a, r_b)
        assert survivors == ["r_a", "r_b"]

    run(scenario())
    # All borrowed lock references must be cleaned up when idle.
    assert not manager._locks and not manager._refs


def test_opposite_discovery_order_and_read_upgrade_do_not_deadlock(tmp_path):
    manager = ResourceLockManager()
    a, b = tmp_path / "a.png", tmp_path / "b.png"

    async def scenario():
        sampled = []
        both_reading = asyncio.Barrier(2)

        async def deliver(first, second):
            initial = True

            async def discover(locks):
                nonlocal initial
                locks.reserve(reads=[first])
                if initial:
                    initial = False
                    await both_reading.wait()
                locks.reserve(writes=[second, first])

            async with manager.prepare(discover):
                sampled.append(first)
                await asyncio.sleep(0)

        async with asyncio.timeout(2):
            await asyncio.gather(deliver(a, b), deliver(b, a))
        assert sorted(sampled) == [a, b]

    run(scenario())


@pytest.mark.parametrize("kind", ["frame", "sheet", "gif", "copy", "preview"])
def test_final_export_paths_block_before_reading_or_anchoring(tmp_path, monkeypatch, kind):
    source = tmp_path / "source.aseprite"
    source.touch()
    root = tmp_path / "export"
    stem = root / "clip"
    args = dict(filename=str(source), output_filename=str(stem))
    if kind == "frame":
        target = stem.with_suffix(".png")
        call = export.export_frame(**args, frame_index=1)
    elif kind == "sheet":
        target = stem.with_suffix(".json")
        call = export.export_spritesheet(**args, data_filename=str(target))
    elif kind == "gif":
        target = stem.with_suffix(".gif")
        call = export.export_sprite(**args, format="gif")
    elif kind == "copy":
        target = stem.with_suffix(".aseprite")
        call = export.copy_sprite(**args)
    else:
        target = root / "preview.gif"
        gif = export.SliceGifTarget(
            slice_name="tile", output_filename=str(stem.with_suffix(".gif")),
            preview=export.GifPreview(output_filename=str(target)),
        )
        call = export.export_animation_gifs(filename=str(source), targets=[gif])

    async def unexpected_batch(*args, **kwargs):
        pytest.fail("A known output is still locked")

    monkeypatch.setattr(AsepriteCommand, "run_command", unexpected_batch)

    async def scenario():
        async with resource_locks.acquire(path_locks(reads=[target])):
            task = asyncio.create_task(call)
            await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert not root.exists() and state.get_active_file() is None

    run(scenario())


@pytest.mark.parametrize("kind", ["sprite", "tag", "layers"])
def test_generated_batch_waits_on_actual_targets_without_replaying(tmp_path, monkeypatch, kind):
    source = tmp_path / "source.aseprite"
    source.touch()
    output = tmp_path / "output"
    names = ["body.png", "eyes.png"] if kind == "layers" else ["hero1.png", "hero2.png"]
    targets = [output / name for name in names]
    staged = []

    async def batch(args):
        directory = Path(args[-1]).parent
        staged.append(directory)
        for name in names:
            Image.new("RGBA", (1, 1), "blue").save(directory / name)

    async def info(filename):
        return {"frames": 2, "tags": [{"name": "walk", "from": 1, "to": 2, "direction": "forward"}]}

    monkeypatch.setattr(AsepriteCommand, "run_command", batch)
    monkeypatch.setattr(export, "read_sprite_info", info)
    args = dict(filename=str(source), output_filename=str(output / "hero.png"))
    if kind == "sprite":
        call = export.export_sprite(**args)
    elif kind == "tag":
        call = export.export_tag(**args, tag_name="walk")
    else:
        call = export.export_layers(filename=str(source), output_directory=str(output))

    async def scenario():
        async with asyncio.timeout(2):
            async with resource_locks.acquire(path_locks(reads=[targets[-1]])):
                task = asyncio.create_task(call)
                await asyncio.sleep(0)
                assert len(staged) == 1 and not task.done()
                async with resource_locks.acquire(path_locks(writes=[source])):
                    assert not any(path.exists() for path in targets)
            receipt = (await task).data
        assert receipt.files == [str(path) for path in targets]
        assert all(path.is_file() for path in targets)
        assert len(staged) == 1 and not staged[0].exists()

    run(scenario())


def test_preparation_releases_partial_locks_and_preserves_implicit_source(tmp_path):
    manager = ResourceLockManager()
    first, second = tmp_path / "z.aseprite", tmp_path / "other.aseprite"
    first.touch()
    second.touch()
    state.set_active_file(str(first))
    output = tmp_path / "a.png"

    async def scenario():
        pending = asyncio.Event()

        async def discover(locks):
            source = locks.source("")
            pending.set()
            locks.reserve(writes=[output])
            return source

        async def read():
            async with manager.prepare(discover) as path:
                return path

        async with asyncio.timeout(2):
            async with manager.acquire(path_locks(writes=[output])):
                task = asyncio.create_task(read())
                await pending.wait()
                async with manager.acquire(path_locks(writes=[first])):
                    state.set_active_file(str(second))
            assert await task == str(first)
            assert state.get_active_file() == str(second)

    run(scenario())
