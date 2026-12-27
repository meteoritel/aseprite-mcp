"""Millisecond-level verification of per-file async RW locks and catalog lock plans."""

import asyncio
from os.path import normcase
from pathlib import Path

import pytest

from aseprite_mcp.core import state
from aseprite_mcp.core.concurrency import ResourceLockManager
from aseprite_mcp.core.minecraft.resources import GuiSpriteTarget
from aseprite_mcp.core.frame_review import EditReview
from aseprite_mcp.tool_catalog import TOOL_CATALOG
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


def test_catalog_lock_planners_sort_multi_file_keys_and_bind_implicit_active_target(tmp_path):
    first = str(tmp_path / "first.aseprite")
    second = str(tmp_path / "second.aseprite")
    preview = str(tmp_path / "saved_preview")

    panel_locks = TOOL_CATALOG["draw_nine_slice_panel"].resources({
        "filename": second,
        "source_filename": first,
    })
    assert panel_locks == sorted([(normcase(second), True), (normcase(first), False)])

    direct_review = TOOL_CATALOG["review_frame"].resources({
        "filename": first,
        "save_preview_to": preview,
    })
    inline_review = TOOL_CATALOG["draw_sprite_maps"].resources({
        "filename": first,
        "review": EditReview(frame_index=1, save_preview_to=preview),
    })
    preview_key = normcase(str(Path(preview).with_suffix(".png")))
    assert (preview_key, True) in direct_review
    assert inline_review == sorted([(normcase(first), True), (preview_key, True)])

    gui_root = tmp_path / "gui"
    gui_locks = TOOL_CATALOG["export_minecraft_gui_sprites"].resources({
        "filename": first,
        "output_directory": str(gui_root),
        "dry_run": False,
        "targets": [GuiSpriteTarget(slice_name="BTN", resource_path="widget/button")],
    })
    assert (normcase(str((gui_root / "widget/button.png").resolve())), True) in gui_locks
    assert (normcase(str((gui_root / "widget/button.png.mcmeta").resolve())), True) in gui_locks

    # Palette extraction is read-only on external PNGs and write-locked on native projects.
    png_path = str(tmp_path / "ref.png")
    assert TOOL_CATALOG["extract_palette"].resources({"filename": png_path}) == [(normcase(png_path), False)]
    assert TOOL_CATALOG["extract_palette"].resources({"filename": first}) == [(normcase(first), True)]

    # Traversal paths yield no valid lock entry instead of crashing the scheduler before tool validation.
    assert TOOL_CATALOG["get_sprite_info"].resources({"filename": "../escape.aseprite"}) == []

    # Model review locks model_path + resource_roots, omitting implicit active file for pure pack previews.
    model_file = str(tmp_path / "pack/assets/demo/models/block/pot.json")
    pack_root = str(tmp_path / "pack")
    pure_model_locks = TOOL_CATALOG["review_minecraft_model"].resources({
        "filename": "",
        "model_path": model_file,
        "resource_roots": [pack_root],
        "textures": None,
        "save_preview_to": "",
    })
    assert pure_model_locks == sorted([(normcase(model_file), False), (normcase(pack_root), False)])
    hybrid_model_locks = TOOL_CATALOG["review_minecraft_model"].resources({
        "filename": first,
        "model_path": model_file,
        "resource_roots": None,
        "textures": None,
        "save_preview_to": preview,
    })
    assert hybrid_model_locks == sorted([
        (normcase(first), False), (normcase(model_file), False), (preview_key, True),
    ])
    create_model_locks = TOOL_CATALOG["create_minecraft_model"].resources({
        "filename": str(tmp_path / "pot"),
        "model_path": model_file,
        "resource_roots": [pack_root],
    })
    assert create_model_locks == sorted([
        (normcase(str(tmp_path / "pot.aseprite")), True), (normcase(model_file), False), (normcase(pack_root), False),
    ])
    update_model_locks = TOOL_CATALOG["update_minecraft_model"].resources({
        "filename": first,
        "model_path": model_file,
        "resource_roots": [pack_root],
    })
    assert update_model_locks == sorted([
        (normcase(first), True), (normcase(model_file), False), (normcase(pack_root), False),
    ])

    # Implicit active file is bound inside bind_active_file() even if global active_file switches later.
    state.set_active_file(first)
    with state.bind_active_file():
        bound_plan = TOOL_CATALOG["draw_sprite_maps"].resources({"filename": "", "review": None})
        state.set_active_file(second)
        assert state.get_active_file() == first
    assert bound_plan == [(normcase(first), True)]
    assert state.get_active_file() == second
