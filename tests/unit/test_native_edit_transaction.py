"""Native edit commit transactions, inline review failure priority, and staging cleanup."""

import asyncio
import json
from pathlib import Path
import struct

from PIL import Image
from mcp.server.mcpserver.exceptions import ToolError
import pytest

from aseprite_mcp.core import editing, frame_review, operations, state
from aseprite_mcp.core.commands import AsepriteCommand, AsepriteProcessError
from aseprite_mcp.core.contracts import Region
from aseprite_mcp.core.editing import ASEPRITE_MAGIC, NativeEditRunner
from aseprite_mcp.core.frame_review import (
    EditReview, FrameReview, ReviewFailure, prepare_edit_review,
)
from aseprite_mcp.core.operations import LuaBatch
from aseprite_mcp.core.results import SpriteMapResult
from aseprite_mcp.core.review_snapshots import ReviewBaseline, ReviewSnapshots
from aseprite_mcp.tools import script, sprite_map
from support import map_edits, payload, run

pytestmark = pytest.mark.unit


def _valid_project_bytes(tag: bytes = b"aseprite-v1") -> bytes:
    return struct.pack("<I4H", 12 + len(tag), ASEPRITE_MAGIC, 1, 2, 3) + tag


def _append_record(path: Path, ok: bool, value: object, *, newline: bool = True) -> None:
    record = {"ok": True, "value": value} if ok else {"ok": False, "error": value}
    encoded = json.dumps(record).encode("utf-8") + (b"\n" if newline else b"")
    with path.open("ab") as stream:
        stream.write(encoded)


def _write_sample(sample_dir: Path, composite: Image.Image, cels: list[bytes | None] = ()) -> None:
    composite.save(sample_dir / "composite.png", format="PNG")
    for index, raw in enumerate(cels, 1):
        if raw is not None:
            (sample_dir / f"cel-{index}.rgba").write_bytes(raw)


def _seed_project(tmp_path: Path, name: str = "sprite.aseprite", tag: bytes = b"initial") -> tuple[Path, bytes]:
    project = tmp_path / name
    original = _valid_project_bytes(tag)
    project.write_bytes(original)
    return project, original


def _sample_meta(width: int, height: int, layers: list[dict[str, object]] | None = None) -> dict[str, object]:
    return {
        "region": {"x": 0, "y": 0, "width": width, "height": height},
        "layers": layers or [],
    }


def _prepared(project: Path, cache: ReviewSnapshots | None = None, **kwargs) -> frame_review.PreparedFrameReview:
    return prepare_edit_review(str(project), EditReview(frame_index=1, **kwargs), cache)


def test_commit_edit_validates_publishes_and_cleans_staging(tmp_path):
    project, _ = _seed_project(tmp_path)
    updated = _valid_project_bytes(b"committed-data")
    seen: list[LuaBatch] = []

    async def fake_batch(batch: LuaBatch) -> str:
        seen.append(batch)
        assert batch.project_output is not None
        assert batch.project_output.parent.parent == project.parent
        assert batch.project_output.parent.name.startswith(".aseprite-edit-")
        batch.project_output.write_bytes(updated)
        _append_record(batch.result_path, True, {"changed": True, "layer_paths": [["ink"]], "data": 7})
        return "edit ok\n"

    runner = NativeEditRunner(fake_batch)
    execution, value = run(runner.execute_edit_with_data("custom_edit", {"x": 1}, int, filename=str(project)))

    assert len(seen) == 1
    assert execution.committed is True
    assert execution.layer_paths == [["ink"]]
    assert execution.stdout == "edit ok\n"
    assert execution.inline_review is None
    assert value == 7
    assert project.read_bytes() == updated
    assert not seen[0].directory.exists()
    assert not list(project.parent.glob(".aseprite-edit-*"))


def test_unchanged_edit_preserves_destination_and_supports_inline_review(tmp_path):
    project, original = _seed_project(tmp_path)
    before_mtime = project.stat().st_mtime_ns
    seen: list[LuaBatch] = []

    async def fake_batch(batch: LuaBatch) -> str:
        seen.append(batch)
        _append_record(batch.result_path, True, {"changed": False, "layer_paths": []})
        if batch.review is not None:
            sample_dir = Path(str(batch.review["directory"]))
            _write_sample(sample_dir, Image.new("RGBA", (2, 2), (0, 0, 0, 0)), [bytes(2 * 2 * 4)])
            _append_record(batch.result_path, True, _sample_meta(2, 2, [{"layer_name": ["ink"], "has_cel": True}]))
        return ""

    runner = NativeEditRunner(fake_batch)
    plain = run(runner.execute_edit_operation("noop", {}, filename=str(project)))
    assert plain.committed is False and plain.inline_review is None
    assert project.read_bytes() == original and project.stat().st_mtime_ns == before_mtime

    reviewed = run(runner.execute_edit_operation(
        "noop", {}, filename=str(project),
        review=_prepared(project, layer_names=[["ink"]], preview_mode="both"),
    ))
    assert len(seen) == 2
    assert seen[1].review is not None and seen[1].review["max_layer_pixels"] == 65_536
    assert reviewed.committed is False
    assert reviewed.inline_review is not None
    assert reviewed.inline_review.write_status == "unchanged"
    assert isinstance(reviewed.inline_review.review, FrameReview)
    assert len(reviewed.inline_review.images) == 2
    assert {warning.code for warning in reviewed.inline_review.warnings} == {
        "transparent_composite", "transparent_cel",
    }
    assert project.read_bytes() == original and project.stat().st_mtime_ns == before_mtime
    assert not any(batch.directory.exists() for batch in seen)
    assert not list(project.parent.glob(".aseprite-edit-*"))


def test_committed_inline_review_renders_diff_persists_preview_and_records_snapshot(tmp_path):
    project, _ = _seed_project(tmp_path)
    saved_preview = tmp_path / "saved-preview.png"
    updated = _valid_project_bytes(b"painted")
    region = Region(x=0, y=0, width=2, height=2)
    old_rgba = bytes(2 * 2 * 4)
    new_image = Image.new("RGBA", (2, 2), (0, 0, 0, 0))
    new_image.putpixel((1, 0), (255, 0, 0, 255))
    new_rgba = new_image.tobytes()

    cache = ReviewSnapshots()
    with cache.record(ReviewBaseline(str(project), 1, region, (("ink",),), old_rgba, (old_rgba,))) as before_id:
        assert before_id is not None

    seen: list[LuaBatch] = []

    async def fake_batch(batch: LuaBatch) -> str:
        seen.append(batch)
        assert batch.project_output is not None and batch.review is not None
        batch.project_output.write_bytes(updated)
        _append_record(batch.result_path, True, {"changed": True, "layer_paths": [["ink"]]})
        _write_sample(Path(str(batch.review["directory"])), new_image, [new_rgba])
        _append_record(batch.result_path, True, _sample_meta(2, 2, [{"layer_name": ["ink"], "has_cel": True}]))
        return ""

    runner = NativeEditRunner(fake_batch)
    prepared = _prepared(
        project, cache, layer_name=["ink"], before_id=before_id, grid_mode="full",
        save_preview_to=str(saved_preview),
    )
    execution = run(runner.execute_edit_operation("paint", {}, filename=str(project), review=prepared))

    assert len(seen) == 1
    assert execution.committed is True
    assert project.read_bytes() == updated
    outcome = execution.inline_review
    assert outcome is not None and outcome.write_status == "committed"
    assert isinstance(outcome.review, FrameReview)
    assert outcome.review.changes is not None
    assert outcome.review.changes.composite == {
        "changed_pixels": 1, "changed_bounds": {"x": 1, "y": 0, "width": 1, "height": 1},
    }
    assert outcome.review.changes.cel == {
        "changed_pixels": 1, "changed_bounds": {"x": 1, "y": 0, "width": 1, "height": 1},
    }
    assert outcome.review.cel is not None and outcome.review.cel.edit is not None
    assert outcome.review.snapshot_id is not None and outcome.review.snapshot_id != before_id
    assert cache.get(outcome.review.snapshot_id).composite == new_rgba
    assert Path(outcome.review.saved_preview_png or "") == saved_preview and saved_preview.is_file()
    assert len(outcome.images) == 1
    assert not seen[0].directory.exists()
    assert not list(project.parent.glob(".aseprite-edit-*"))


@pytest.mark.parametrize("with_review", [False, True])
@pytest.mark.parametrize("fault_kind,expected", [
    ("missing_result", "readable result"),
    ("empty_result", "incomplete result"),
    ("truncated_record1", "incomplete result"),
    ("invalid_schema", "invalid result"),
    ("oversized_record1", "exceeded"),
    ("lua_failure", "edit boom"),
    ("missing_staged", "saved no project"),
    ("short_header", "complete native project"),
    ("bad_magic", "invalid native project"),
    ("wrong_size", "invalid native project"),
    ("replace_locked", "destination locked"),
    ("process_before_record1", "exited with code 7"),
    ("output_budget_after_record1", "output exceeded"),
    ("cancelled_after_record1", None),
])
def test_precommit_faults_preserve_destination_and_clean_staging(
    tmp_path, monkeypatch, with_review, fault_kind, expected,
):
    project, original = _seed_project(tmp_path)
    batch_dirs: list[Path] = []
    if fault_kind == "oversized_record1":
        monkeypatch.setattr(operations, "MAX_OUTPUT_BYTES", 32)
    if fault_kind == "replace_locked":
        real_replace = editing.os.replace

        def fail_replace(source, destination):
            if Path(destination) == project:
                raise OSError("project destination locked")
            return real_replace(source, destination)

        monkeypatch.setattr(editing.os, "replace", fail_replace)

    async def fake_batch(batch: LuaBatch) -> str:
        batch_dirs.append(batch.directory)
        assert batch.project_output is not None
        if fault_kind == "missing_result":
            batch.project_output.write_bytes(_valid_project_bytes(b"new"))
            return ""
        if fault_kind == "empty_result":
            batch.result_path.write_bytes(b"")
            return ""
        if fault_kind == "truncated_record1":
            _append_record(batch.result_path, True, {"changed": True, "layer_paths": []}, newline=False)
            return ""
        if fault_kind == "invalid_schema":
            _append_record(batch.result_path, True, {"changed": True})
            return ""
        if fault_kind == "oversized_record1":
            _append_record(batch.result_path, True, {"changed": False, "layer_paths": [["x" * 64]]})
            return ""
        if fault_kind == "lua_failure":
            _append_record(batch.result_path, False, "edit boom")
            return ""
        if fault_kind == "missing_staged":
            _append_record(batch.result_path, True, {"changed": True, "layer_paths": []})
            return ""
        if fault_kind == "short_header":
            batch.project_output.write_bytes(b"\x01\x02")
            _append_record(batch.result_path, True, {"changed": True, "layer_paths": []})
            return ""
        if fault_kind == "bad_magic":
            batch.project_output.write_bytes(struct.pack("<I4H", 12, 0x1234, 1, 2, 3))
            _append_record(batch.result_path, True, {"changed": True, "layer_paths": []})
            return ""
        if fault_kind == "wrong_size":
            batch.project_output.write_bytes(struct.pack("<I4H", 99, ASEPRITE_MAGIC, 1, 2, 3))
            _append_record(batch.result_path, True, {"changed": True, "layer_paths": []})
            return ""
        if fault_kind == "replace_locked":
            batch.project_output.write_bytes(_valid_project_bytes(b"locked"))
            _append_record(batch.result_path, True, {"changed": True, "layer_paths": []})
            return ""
        if fault_kind == "process_before_record1":
            raise AsepriteProcessError("Aseprite exited with code 7", "")
        batch.project_output.write_bytes(_valid_project_bytes(b"must-not-publish"))
        _append_record(batch.result_path, True, {"changed": True, "layer_paths": []})
        if fault_kind == "output_budget_after_record1":
            raise ToolError("Aseprite output exceeded 16777216 bytes")
        raise asyncio.CancelledError()

    runner = NativeEditRunner(fake_batch)
    review = _prepared(project) if with_review else None
    if fault_kind == "cancelled_after_record1":
        with pytest.raises(asyncio.CancelledError):
            run(runner.execute_edit_operation("edit", {}, filename=str(project), review=review))
    else:
        with pytest.raises(ToolError, match=expected):
            run(runner.execute_edit_operation("edit", {}, filename=str(project), review=review))

    assert project.read_bytes() == original
    assert batch_dirs and all(not directory.exists() for directory in batch_dirs)
    assert not list(project.parent.glob(".aseprite-edit-*"))


def test_process_error_without_review_never_publishes_even_with_record1(tmp_path):
    project, original = _seed_project(tmp_path)

    async def fake_batch(batch: LuaBatch) -> str:
        assert batch.project_output is not None
        batch.project_output.write_bytes(_valid_project_bytes(b"crashed"))
        _append_record(batch.result_path, True, {"changed": True, "layer_paths": []})
        raise AsepriteProcessError("Aseprite exited with code 2", "diag")

    runner = NativeEditRunner(fake_batch)
    with pytest.raises(AsepriteProcessError, match="code 2"):
        run(runner.execute_edit_operation("edit", {}, filename=str(project)))

    assert project.read_bytes() == original
    assert not list(project.parent.glob(".aseprite-edit-*"))


@pytest.mark.parametrize("fault_kind,changed,expected", [
    ("timeout_committed", True, "Aseprite timed out"),
    ("timeout_unchanged", False, "Aseprite timed out"),
    ("lua_review_error", True, "Frame index 2 out of range"),
    ("missing_record2", True, "incomplete result"),
    ("truncated_record2", True, "incomplete result"),
    ("invalid_record2", True, "invalid result"),
    ("oversized_record2", True, "exceeded"),
    ("missing_composite", True, "readable composite PNG"),
    ("wrong_dimensions", True, "unexpected composite dimensions"),
    ("wrong_layer_count", True, "incomplete frame review metadata"),
    ("sampling_budget", True, "Layer review exceeds the pixel budget"),
    ("preview_budget", True, "preview_scale=3"),
    ("save_preview_error", True, "preview disk full"),
])
def test_postcommit_review_failures_preserve_write_status_and_stdout(
    tmp_path, monkeypatch, fault_kind, changed, expected,
):
    project, original = _seed_project(tmp_path)
    updated = _valid_project_bytes(b"committed-despite-review-fault")
    batch_dirs: list[Path] = []
    if fault_kind == "oversized_record2":
        monkeypatch.setattr(operations, "MAX_OUTPUT_BYTES", 80)
    if fault_kind == "save_preview_error":
        def fail_preview(source, target, *, inputs):
            raise OSError("preview disk full")

        monkeypatch.setattr(frame_review, "publish_preview", fail_preview)

    async def fake_batch(batch: LuaBatch) -> str:
        batch_dirs.append(batch.directory)
        assert batch.project_output is not None and batch.review is not None
        sample_dir = Path(str(batch.review["directory"]))
        if changed:
            batch.project_output.write_bytes(updated)
        _append_record(batch.result_path, True, {"changed": changed, "layer_paths": [["ink"]] if changed else []})

        if fault_kind in {"timeout_committed", "timeout_unchanged"}:
            raise AsepriteProcessError("Aseprite timed out after 60 seconds", "user line\n")
        if fault_kind == "lua_review_error":
            _append_record(batch.result_path, False, "Frame index 2 out of range")
            return "user line\n"
        if fault_kind == "missing_record2":
            return "user line\n"
        if fault_kind == "truncated_record2":
            _append_record(batch.result_path, True, _sample_meta(2, 2), newline=False)
            return "user line\n"
        if fault_kind == "invalid_record2":
            _append_record(batch.result_path, True, {"region": "bad"})
            return "user line\n"
        if fault_kind == "oversized_record2":
            _append_record(batch.result_path, True, _sample_meta(2, 2, [{"layer_name": ["x" * 120], "has_cel": False}]))
            return "user line\n"
        if fault_kind == "missing_composite":
            _append_record(batch.result_path, True, _sample_meta(2, 2))
            return "user line\n"
        if fault_kind == "wrong_dimensions":
            _write_sample(sample_dir, Image.new("RGBA", (1, 1), (255, 0, 0, 255)))
            _append_record(batch.result_path, True, _sample_meta(2, 2))
            return "user line\n"
        if fault_kind == "wrong_layer_count":
            _write_sample(sample_dir, Image.new("RGBA", (2, 2), (255, 0, 0, 255)))
            _append_record(batch.result_path, True, _sample_meta(2, 2, []))
            return "user line\n"
        if fault_kind == "sampling_budget":
            _append_record(batch.result_path, True, {
                "budget_exceeded": {
                    "kind": "layer_pixels",
                    "region": {"x": 0, "y": 0, "width": 512, "height": 512},
                    "layer_count": 1,
                    "required_pixels": 512 * 512 * 2,
                    "max_pixels": 65_536,
                },
            })
            return "user line\n"
        if fault_kind == "preview_budget":
            _write_sample(sample_dir, Image.new("RGBA", (256, 54), (255, 0, 0, 255)))
            _append_record(batch.result_path, True, _sample_meta(256, 54))
            return "user line\n"
        _write_sample(sample_dir, Image.new("RGBA", (2, 2), (255, 0, 0, 255)))
        _append_record(batch.result_path, True, _sample_meta(2, 2))
        return "user line\n"

    review_kwargs: dict[str, object] = {}
    if fault_kind == "wrong_layer_count":
        review_kwargs["layer_name"] = ["ink"]
    elif fault_kind == "sampling_budget":
        review_kwargs.update(layer_name=["ink"], preview_mode="layer")
    elif fault_kind == "preview_budget":
        review_kwargs.update(preview_scale=4, backgrounds=["light", "#ebd8af"], diagnostic_views=["grayscale"])
    elif fault_kind == "save_preview_error":
        review_kwargs["save_preview_to"] = str(tmp_path / "persisted.png")

    runner = NativeEditRunner(fake_batch)
    execution = run(runner.execute_edit_operation("edit", {}, filename=str(project), review=_prepared(project, **review_kwargs)))

    assert execution.committed is changed
    assert execution.stdout == "user line\n"
    assert project.read_bytes() == (updated if changed else original)
    outcome = execution.inline_review
    assert outcome is not None
    assert outcome.write_status == ("committed" if changed else "unchanged")
    assert isinstance(outcome.review, ReviewFailure)
    assert expected in outcome.review.error
    assert outcome.warnings == [] and outcome.images == []
    if fault_kind == "preview_budget":
        assert outcome.review.preview_budget is not None
        assert outcome.review.preview_budget.retry_preview_scale == 3
    if fault_kind == "sampling_budget":
        assert outcome.review.sampling_budget is not None
        assert outcome.review.sampling_budget.kind == "layer_pixels"
        assert outcome.review.sampling_budget.suggested_region is not None
        suggested = outcome.review.sampling_budget.suggested_region
        assert suggested.width * suggested.height <= 32_768
        steps = frame_review.inline_review_steps(outcome.review, EditReview(frame_index=1, **review_kwargs), str(project))
        assert len(steps) == 1 and steps[0].tool == "review_frame" and steps[0].missing_args == ["region"]
        assert "region" not in steps[0].args and "before_id" not in steps[0].args
    assert batch_dirs and all(not directory.exists() for directory in batch_dirs)
    assert not list(project.parent.glob(".aseprite-edit-*"))


def test_managed_script_isolates_working_copy_and_commits_on_postcommit_timeout(tmp_path):
    project, original = _seed_project(tmp_path)
    updated = _valid_project_bytes(b"managed-saved")
    source_code = 'print("hello from script")'

    async def failing_script(batch: LuaBatch) -> str:
        assert batch.operation == "run_managed_script"
        assert batch.filename is not None and Path(batch.filename) != project
        assert Path(batch.filename).read_bytes() == original
        assert Path(str(batch.arguments["script"])).read_text(encoding="utf-8") == source_code
        # Mutating the working copy must never leak into the destination on failure.
        Path(batch.filename).write_bytes(_valid_project_bytes(b"dirty-working-copy"))
        _append_record(batch.result_path, False, "script error")
        return ""

    with pytest.raises(ToolError, match="script error"):
        run(NativeEditRunner(failing_script).execute_managed_script(source_code, str(project)))
    assert project.read_bytes() == original
    assert not list(project.parent.glob(".aseprite-edit-*"))

    async def timed_out_review(batch: LuaBatch) -> str:
        assert batch.project_output is not None and batch.review is not None
        batch.project_output.write_bytes(updated)
        _append_record(batch.result_path, True, {"changed": True, "layer_paths": []})
        raise AsepriteProcessError("Aseprite timed out after 60 seconds", "hello from script\n")

    execution = run(NativeEditRunner(timed_out_review).execute_managed_script(
        source_code, str(project), review=_prepared(project),
    ))
    assert execution.committed is True
    assert execution.stdout == "hello from script\n"
    assert project.read_bytes() == updated
    assert execution.inline_review is not None
    assert execution.inline_review.write_status == "committed"
    assert isinstance(execution.inline_review.review, ReviewFailure)
    assert "Aseprite timed out" in execution.inline_review.review.error
    assert not list(project.parent.glob(".aseprite-edit-*"))


def test_tool_adapters_wire_transaction_active_file_and_unmanaged_script_status(tmp_path, monkeypatch):
    project, original = _seed_project(tmp_path, "target.aseprite")
    other, _ = _seed_project(tmp_path, "other.aseprite")
    updated = _valid_project_bytes(b"map-saved")
    state.set_active_file(str(other))

    async def precommit_fail(batch: LuaBatch) -> str:
        _append_record(batch.result_path, False, "bad layer")
        return ""

    monkeypatch.setattr(editing, "_default_runner", NativeEditRunner(precommit_fail))
    maps = map_edits([{"layer_name": "ink", "frame_index": 1, "rows": ["A"], "palette": {"A": "#ff0000"}}])
    with pytest.raises(ToolError, match="bad layer"):
        run(sprite_map.draw_sprite_maps(filename=str(project), maps=maps, review=EditReview(frame_index=1)))
    assert state.get_active_file() == str(other)
    assert project.read_bytes() == original

    async def commit_then_review_fail(batch: LuaBatch) -> str:
        assert batch.project_output is not None and batch.review is not None
        batch.project_output.write_bytes(updated)
        map_result = SpriteMapResult(write_status="committed", patches=[], palette_changed=False).model_dump()
        _append_record(batch.result_path, True, {"changed": True, "layer_paths": [["ink"]], "data": map_result})
        _append_record(batch.result_path, False, "review boom")
        return ""

    monkeypatch.setattr(editing, "_default_runner", NativeEditRunner(commit_then_review_fail))
    map_out = run(sprite_map.draw_sprite_maps(filename=str(project), maps=maps, review=EditReview(frame_index=1)))
    map_data = payload(map_out)
    assert state.get_active_file() == str(project)
    assert project.read_bytes() == updated
    assert map_data["write_status"] == "committed" and map_data["review"]["error"] == "review boom"

    # Non-auto_save run_lua_script keeps disk-digest write_status semantics (unchanged / changed_on_disk / unavailable).
    async def fake_sample_frame(filename, frame_index, region, refs, *, max_pixels):
        if not Path(filename).is_file():
            raise ToolError("project missing on disk")
        img = Image.new("RGBA", (2, 2), (255, 0, 0, 255))
        return frame_review.ReviewSample(region=Region(x=0, y=0, width=2, height=2), layers=[]), img.tobytes(), []

    monkeypatch.setattr(frame_review, "sample_frame", fake_sample_frame)

    async def unchanged_user_script(source, filename):
        return "ran unchanged\n"

    monkeypatch.setattr(AsepriteCommand, "execute_user_script", staticmethod(unchanged_user_script))
    unchanged_out = payload(run(script.run_lua_script("print(1)", filename=str(project), review=EditReview(frame_index=1))))
    assert unchanged_out["write_status"] == "unchanged"
    assert any(w["code"] == "unchanged_on_disk" for w in unchanged_out["warnings"])

    async def mutating_user_script(source, filename):
        Path(filename).write_bytes(_valid_project_bytes(b"externally-saved"))
        return "ran mutated\n"

    monkeypatch.setattr(AsepriteCommand, "execute_user_script", staticmethod(mutating_user_script))
    changed_out = payload(run(script.run_lua_script("print(2)", filename=str(project), review=EditReview(frame_index=1))))
    assert changed_out["write_status"] == "changed_on_disk"
    assert not any(w["code"] == "unchanged_on_disk" for w in changed_out["warnings"])

    async def deleting_user_script(source, filename):
        Path(filename).unlink()
        return "deleted\n"

    monkeypatch.setattr(AsepriteCommand, "execute_user_script", staticmethod(deleting_user_script))
    unavailable_out = payload(run(script.run_lua_script("print(3)", filename=str(project), review=EditReview(frame_index=1))))
    assert unavailable_out["write_status"] == "unavailable"
    assert "project missing on disk" in unavailable_out["review"]["error"]
