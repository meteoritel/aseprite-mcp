"""Version conflicts and ownership changes at the publication boundary."""

import json
import os
from pathlib import Path
import stat
import struct

from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image
import pytest

from aseprite_mcp.core import editing, static_delivery
from aseprite_mcp.core.concurrency import resource_locks
from aseprite_mcp.core.contracts import Region, StructuredToolError
from aseprite_mcp.core.file_publication import (
    FileReplacement, check_paths, input_file, observe_target, publish_files,
)
from aseprite_mcp.core.pixel_sample import CelSamples
from aseprite_mcp.tools import canvas, quality, scene
from support import run

pytestmark = pytest.mark.unit


def _plan(root: Path, name: str, previous: bytes | None = None) -> FileReplacement:
    staged = root / (name + ".ready")
    target = root / name
    staged.write_bytes(b"ours")
    if previous is not None:
        target.write_bytes(previous)
    return FileReplacement(staged, observe_target(target, name))


def _rewrite_preserving_time(path: Path, content: bytes) -> None:
    old = path.stat()
    assert old.st_size == len(content)
    path.write_bytes(content)
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
    assert old.st_mtime_ns == path.stat().st_mtime_ns


def test_late_input_conflict_preserves_all_targets(tmp_path, monkeypatch):
    ground = tmp_path / "ground.png"
    ground.write_bytes(b"ground")
    first = _plan(tmp_path, "cover.png", b"old")
    last = tmp_path / "page-9.png"
    last.hardlink_to(ground)
    inputs = [input_file(ground, slot) for slot in ("ground", "slot[2]")]
    output = observe_target(last, "page[9]")
    monkeypatch.setattr(os, "replace", lambda *_: pytest.fail("unexpected replacement"))
    monkeypatch.setattr(os, "link", lambda *_: pytest.fail("unexpected creation"))
    with pytest.raises(ToolError, match=r"slot\[2\].*ground.png.*page\[9\].*page-9.png"):
        publish_files([first, FileReplacement(first.source, output)], inputs=inputs)
    assert first.target.path.read_bytes() == b"old"
    assert last.read_bytes() == b"ground"
    assert not list(tmp_path.glob(".aseprite-publish-*"))

    nested = tmp_path / "unused.png"
    parent = observe_target(nested, "image")
    child = observe_target(nested / "page.png", "manifest")
    with pytest.raises(ToolError, match="image.*manifest"):
        publish_files([FileReplacement(first.source, child), FileReplacement(first.source, parent)])
    assert not nested.exists()
    check_paths(inputs, [observe_target(tmp_path / "other" / ground.name, "output")])


def test_content_change_on_same_inode_is_not_approved_by_overwrite(tmp_path):
    source = tmp_path / "source"
    source.write_bytes(b"red")
    dependency = input_file(source, "source_filename")
    plan = _plan(tmp_path, "sprite", b"old")
    _rewrite_preserving_time(source, b"ink")
    with pytest.raises(StructuredToolError) as error:
        publish_files([plan], inputs=[dependency])
    assert error.value.payload.write_status == "not_started"
    assert not error.value.payload.files[0].applied
    assert plan.target.path.read_bytes() == b"old"


@pytest.mark.parametrize("race", [True, False])
def test_exclusive_install_never_falls_back_to_replace(tmp_path, monkeypatch, race):
    plan = _plan(tmp_path, "new.bin")

    def blocked(source, destination):
        if race:
            destination.write_bytes(b"other")
            raise FileExistsError
        raise NotImplementedError("no hard links")

    monkeypatch.setattr(os, "link", blocked)
    with pytest.raises(StructuredToolError) as error:
        publish_files([plan])
    assert error.value.payload.write_status == "not_started"
    assert error.value.payload.stage == "commit"
    if race:
        assert plan.target.path.read_bytes() == b"other"
    else:
        assert not plan.target.path.exists()
        assert "no hard links" in str(error.value)


def test_replaced_before_confirmation_preserves_foreign_identity_and_backup(tmp_path, monkeypatch):
    plan = _plan(tmp_path, "asset.png", b"old")
    next_item = _plan(tmp_path, "unwritten")
    foreign = tmp_path / "foreign"
    foreign.write_bytes(b"ours")
    identity = foreign.stat().st_ino
    replace = os.replace

    def intervene(source, destination):
        replace(source, destination)
        replace(foreign, destination)

    monkeypatch.setattr(os, "replace", intervene)
    with pytest.raises(StructuredToolError) as error:
        publish_files([plan, next_item])
    failure = error.value.payload
    assert failure.write_status == "recovery_required" and failure.stage == "confirm"
    first, second = failure.files
    assert first.applied and not first.restored and first.error
    assert Path(first.backup).read_bytes() == b"old"
    assert plan.target.path.stat().st_ino == identity
    assert not second.applied and not next_item.target.path.exists()


@pytest.mark.parametrize("deleted", [False, True])
def test_intervening_delete_is_not_undone_during_recovery(tmp_path, monkeypatch, deleted):
    target = tmp_path / "first"
    target.write_bytes(b"old")
    target.chmod(0o640)
    mode = stat.S_IMODE(target.stat().st_mode)
    first = _plan(tmp_path, "first")
    second = _plan(tmp_path, "second")
    third = _plan(tmp_path, "third")
    link = os.link

    def stop_on_third(source, destination):
        if destination == third.target.path:
            assert stat.S_IMODE(target.stat().st_mode) == mode
            if deleted:
                target.unlink()
            raise OSError("cannot install")
        link(source, destination)

    monkeypatch.setattr(os, "link", stop_on_third)
    with pytest.raises(StructuredToolError) as error:
        publish_files([first, second, third])
    failure = error.value.payload
    previous, added, rejected = failure.files
    assert previous.applied and previous.restored == (not deleted)
    assert added.applied and added.restored and not second.target.path.exists()
    assert not rejected.applied and not third.target.path.exists()
    if deleted:
        assert failure.write_status == "recovery_required"
        assert not target.exists()
        assert Path(previous.backup).read_bytes() == b"old"
    else:
        assert failure.write_status == "restored"
        assert target.read_bytes() == b"old" and stat.S_IMODE(target.stat().st_mode) == mode
        assert not list(tmp_path.glob(".aseprite-publish-*"))


def test_preserved_missing_metadata_appears_during_encoding(tmp_path, monkeypatch):
    png = tmp_path / "tile.png"
    preserved = tmp_path / "tile.png.mcmeta"
    encode = static_delivery.apply_png_encoding

    def add_metadata(path, encoding):
        encode(path, encoding)
        preserved.write_bytes(b'{"animation":{}}')

    async def prepare(locks):
        return static_delivery.StaticDelivery(locks, tmp_path, [png], inputs=(), dry_run=False)

    async def deliver():
        async with resource_locks.prepare(prepare) as delivery:
            delivery.publish([Image.new("RGBA", (1, 2), "red")], overwrite="all", png_encoding="indexed")

    monkeypatch.setattr(static_delivery, "apply_png_encoding", add_metadata)
    with pytest.raises(StructuredToolError) as error:
        run(deliver())
    assert error.value.payload.write_status == "not_started"
    assert ".mcmeta" in str(error.value)
    assert not png.exists()
    assert json.loads(preserved.read_bytes()) == {"animation": {}}


def test_clean_binds_version_before_sampling(tmp_path, monkeypatch):
    path = tmp_path / "ink.aseprite"
    path.write_bytes(b"old")

    async def sample(*args, **kwargs):
        _rewrite_preserving_time(path, b"new")
        region = Region(width=3, height=3)
        image = Image.new("RGBA", (3, 3), "red")
        image.putpixel((1, 1), (0, 0, 255, 255))
        return CelSamples(region, region, ["ink"], {1: image.tobytes()})

    async def unexpected_batch(batch):
        pytest.fail("sample no longer describes this project")

    monkeypatch.setattr(quality, "sample_cels", sample)
    monkeypatch.setattr(editing, "_default_runner", editing.NativeEditRunner(unexpected_batch))
    with pytest.raises(ToolError, match="changed"):
        run(quality.clean_isolated_pixels(filename=str(path), layer_name="ink"))
    assert path.read_bytes() == b"new"


@pytest.mark.parametrize("dimensions", [(0, 5, 1), (1, 0, 1), (1, 5, 0)])
def test_native_rejects_empty_frame_or_canvas(tmp_path, dimensions):
    staged = tmp_path / "output.ase"
    staged.write_bytes(struct.pack("<I4H", 12, editing.ASEPRITE_MAGIC, *dimensions))
    with pytest.raises(ToolError, match="invalid native project"):
        editing.validate_native_project(staged)


@pytest.mark.parametrize("operation", ["create", "merge", "managed"])
def test_native_inputs_and_destinations_stay_bound_until_commit(tmp_path, monkeypatch, operation):
    source = tmp_path / "base.ase"
    source.write_bytes(b"one")
    target = tmp_path / "out.ase"
    runs = []

    async def batch(job):
        runs.append(job.operation)
        if operation == "create":
            target.write_bytes(b"other")
            data = {"palette_size": 0}
        elif operation == "merge":
            _rewrite_preserving_time(source, b"two")
            data = []
        else:
            assert Path(job.filename) != source and Path(job.filename).read_bytes() == b"one"
            _rewrite_preserving_time(source, b"two")
            data = None
        job.project_output.write_bytes(struct.pack("<I4H", 12, editing.ASEPRITE_MAGIC, 1, 5, 1))
        edit = {"changed": True, "layer_paths": []}
        if data is not None:
            edit["data"] = data
        record = json.dumps({"ok": True, "value": edit})
        job.result_path.write_text(record + "\n", encoding="utf-8")
        return ""

    monkeypatch.setattr(editing, "_default_runner", editing.NativeEditRunner(batch))
    with pytest.raises(StructuredToolError) as error:
        if operation == "create":
            run(canvas.create_canvas(5, 1, filename=str(target)))
        elif operation == "merge":
            frames = [scene.FrameSource(filename=str(source))] * 2
            run(scene.merge_sprites_as_frames(sources=frames, filename=str(target)))
        else:
            run(editing.execute_managed_script("return", str(source)))
    assert error.value.payload.write_status == "not_started"
    assert len(runs) == 1 and not list(tmp_path.glob(".aseprite-edit-*"))
    if operation == "create":
        assert target.read_bytes() == b"other"
    else:
        assert source.read_bytes() == b"two" and not target.exists()


def test_missing_backup_is_not_reported_as_recoverable(tmp_path, monkeypatch):
    plan = _plan(tmp_path, "asset", b"old")
    replace = os.replace

    def lose_backup(staged, target):
        replace(staged, target)
        (staged.parent / "previous").unlink()
        target.write_bytes(b"foreign")

    monkeypatch.setattr(os, "replace", lose_backup)
    with pytest.raises(StructuredToolError) as error:
        publish_files([plan])
    failure = error.value.payload
    assert failure.write_status == "recovery_required"
    item, = failure.files
    assert item.applied and not item.restored and item.backup is None
    assert "backup unavailable" in item.error
    assert plan.target.path.read_bytes() == b"foreign"


def test_read_only_staging_cleanup_preserves_dependency_error(tmp_path):
    target = tmp_path / "protected"
    target.write_bytes(b"before")
    target.chmod(stat.S_IREAD)
    try:
        plan = _plan(tmp_path, "protected")
        source = tmp_path / "input"
        source.write_bytes(b"old")
        dependency = input_file(source, "source_filename")
        source.write_bytes(b"new")
        with pytest.raises(StructuredToolError, match="source_filename.*changed") as error:
            publish_files([plan], inputs=[dependency])
        assert error.value.payload.write_status == "not_started"
        assert not list(tmp_path.glob(".aseprite-publish-*"))
        assert target.read_bytes() == b"before"
    finally:
        target.chmod(stat.S_IREAD | stat.S_IWRITE)
