"""Acceptance tests for fixed/dynamic export and preview publication conditions."""

from __future__ import annotations

import asyncio
from pathlib import Path
import stat
from types import SimpleNamespace

from PIL import Image
from mcp.server.mcpserver.exceptions import ToolError
import pytest

from aseprite_mcp.core import file_publication, frame_review
from aseprite_mcp.core.concurrency import lock_frame_review
from aseprite_mcp.core.file_publication import input_file
from aseprite_mcp.tools import analysis, export, review

pytestmark = pytest.mark.unit


def _run(coro):
    return asyncio.run(coro)


def _png(path: Path, color: str = "red", size: tuple[int, int] = (1, 1)) -> Path:
    Image.new("RGBA", size, color).save(path)
    return path


def _sprite_info() -> dict[str, object]:
    return {"width": 1, "height": 1, "frames": 1, "durations_ms": [100], "tags": []}


async def _forbidden_operation(*args, **kwargs):
    raise AssertionError("Aseprite operation must not run after a path conflict")


async def _forbidden_batch(*args, **kwargs):
    raise AssertionError("Aseprite batch must not run after a path conflict")


def _write_png_from_save_as(args: list[str], color: str = "red") -> Path:
    staged = Path(args[args.index("--save-as") + 1])
    _png(staged, color)
    return staged


def test_fixed_frame_conflict_rejects_before_rendering_but_distinct_paths_publish(tmp_path, monkeypatch):
    source = _png(tmp_path / "source.png")
    monkeypatch.setattr(export.AsepriteCommand, "run_command", _forbidden_batch)

    with pytest.raises(ToolError, match="distinct paths"):
        _run(export.export_frame(filename=str(source), frame_index=1, output_filename=str(source)))

    async def batch(args):
        _write_png_from_save_as(args, "blue")

    async def info(filename):
        return _sprite_info()

    monkeypatch.setattr(export.AsepriteCommand, "run_command", batch)
    monkeypatch.setattr(export, "read_sprite_info", info)
    monkeypatch.setattr(export, "select_frames", lambda info, frame_index=None, tag_name="": ([1], "forward"))
    target = tmp_path / "other" / "source.png"
    result = _run(export.export_frame(filename=str(source), frame_index=1, output_filename=str(target)))
    assert result.data.files == [str(target)]
    assert target.is_file()
    assert source.is_file()


def test_spritesheet_duplicate_and_changed_targets_write_nothing(tmp_path, monkeypatch):
    source = _png(tmp_path / "source.png")
    monkeypatch.setattr(export.AsepriteCommand, "run_command", _forbidden_batch)
    target = tmp_path / "sheet.png"
    with pytest.raises(ToolError, match="distinct paths"):
        _run(export.export_spritesheet(
            filename=str(source), output_filename=str(target), data_filename=str(target),
        ))
    assert not target.exists()

    data_target = tmp_path / "sheet.json"
    target.write_bytes(b"old sheet")
    data_target.write_bytes(b"old data")

    async def batch(args):
        _png(Path(args[args.index("--sheet") + 1]), "blue")
        data_path = Path(args[args.index("--data") + 1])
        data_path.write_text('{"frames": [{}]}', encoding="utf-8")
        target.write_bytes(b"external sheet")

    async def info(filename):
        return _sprite_info()

    monkeypatch.setattr(export.AsepriteCommand, "run_command", batch)
    monkeypatch.setattr(export, "read_sprite_info", info)
    monkeypatch.setattr(export, "select_frames", lambda info, frame_index=None, tag_name="": ([1], "forward"))
    with pytest.raises(ToolError, match="changed.*Re-read"):
        _run(export.export_spritesheet(
            filename=str(source), output_filename=str(target), data_filename=str(data_target),
        ))
    assert target.read_bytes() == b"external sheet"
    assert data_target.read_bytes() == b"old data"
    assert not list(tmp_path.glob(".aseprite-publish-*"))


def test_spritesheet_commit_failure_restores_both_existing_targets(tmp_path, monkeypatch):
    source = _png(tmp_path / "source.png")
    target = tmp_path / "sheet.png"
    data_target = tmp_path / "sheet.json"
    target.write_bytes(b"old sheet")
    data_target.write_bytes(b"old data")

    async def batch(args):
        _png(Path(args[args.index("--sheet") + 1]), "blue")
        data_path = Path(args[args.index("--data") + 1])
        data_path.write_text('{"frames": [{}]}', encoding="utf-8")

    async def info(filename):
        return _sprite_info()

    original_replace = file_publication.os.replace

    def fail_data_replace(source_path, destination_path):
        if Path(destination_path) == data_target:
            raise OSError("data destination locked")
        return original_replace(source_path, destination_path)

    monkeypatch.setattr(export.AsepriteCommand, "run_command", batch)
    monkeypatch.setattr(export, "read_sprite_info", info)
    monkeypatch.setattr(export, "select_frames", lambda info, frame_index=None, tag_name="": ([1], "forward"))
    monkeypatch.setattr(file_publication.os, "replace", fail_data_replace)
    with pytest.raises(ToolError, match="Could not publish export"):
        _run(export.export_spritesheet(
            filename=str(source), output_filename=str(target), data_filename=str(data_target),
        ))
    assert target.read_bytes() == b"old sheet"
    assert data_target.read_bytes() == b"old data"
    assert not list(tmp_path.glob(".aseprite-publish-*"))


def test_dynamic_layers_source_change_after_generation_prevents_publish(tmp_path, monkeypatch):
    source = tmp_path / "source.aseprite"
    source.write_bytes(b"old source")
    output = tmp_path / "output"

    async def batch(args):
        directory = Path(args[args.index("--save-as") + 1]).parent
        _png(directory / "layer.png", "blue")
        source.write_bytes(b"changed source")

    monkeypatch.setattr(export.AsepriteCommand, "run_command", batch)
    with pytest.raises(ToolError, match="changed"):
        _run(export.export_layers(filename=str(source), output_directory=str(output)))
    assert not (output / "layer.png").exists()
    assert not list(output.glob(".aseprite-export-*"))


def test_dynamic_numbered_export_source_change_releases_without_publishing(tmp_path, monkeypatch):
    source = tmp_path / "source.aseprite"
    source.write_bytes(b"old source")
    target = tmp_path / "hero.png"

    async def batch(args):
        directory = Path(args[-1]).parent
        _png(directory / "hero1.png", "red")
        _png(directory / "hero2.png", "blue")
        source.write_bytes(b"changed source")

    monkeypatch.setattr(export.AsepriteCommand, "run_command", batch)
    with pytest.raises(ToolError, match="changed"):
        _run(export.export_sprite(filename=str(source), output_filename=str(target), format="png"))
    assert not (tmp_path / "hero1.png").exists()
    assert not (tmp_path / "hero2.png").exists()


def test_atlas_group_animation_and_fixed_sprite_conflict_before_rendering(tmp_path, monkeypatch):
    source_png = _png(tmp_path / "source.png")
    monkeypatch.setattr(export, "_snapshot_slices", _forbidden_operation)
    monkeypatch.setattr(export, "run_operation", _forbidden_operation)
    monkeypatch.setattr(export.AsepriteCommand, "run_command", _forbidden_batch)

    with pytest.raises(ToolError, match="distinct paths"):
        _run(export.export_atlas(
            filename=str(source_png), output_filename=str(source_png),
            data_filename=str(tmp_path / "atlas.json"), slice_names=["tile"],
        ))
    with pytest.raises(ToolError, match="distinct paths"):
        _run(export.export_group_sprites(
            filename=str(source_png), container_group=["group"],
            targets=[export.GroupSpriteExport(layer_name="tile", output_filename=str(source_png))],
        ))
    duplicate = tmp_path / "same.gif"
    source_native = tmp_path / "source.aseprite"
    source_native.write_bytes(b"native source")
    with pytest.raises(ToolError, match="distinct paths"):
        _run(export.export_animation_gifs(
            filename=str(source_native),
            targets=[export.SliceGifTarget(
                slice_name="tile", output_filename=str(duplicate),
                preview=export.GifPreview(output_filename=str(duplicate), scale=2),
            )],
        ))
    source_gif = tmp_path / "source.gif"
    source_gif.write_bytes(b"source gif")
    with pytest.raises(ToolError, match="distinct paths"):
        _run(export.export_sprite(filename=str(source_gif), output_filename=str(source_gif), format="gif"))


def test_copy_sprite_observes_destination_and_preserves_same_file_noop(tmp_path, monkeypatch):
    source = tmp_path / "source.aseprite"
    source.write_bytes(b"project")
    calls = []

    async def execute(operation, arguments, filename=None, *, destination=None, inputs=(), review=None):
        calls.append((operation, filename, destination, inputs))
        return SimpleNamespace()

    monkeypatch.setattr(export, "execute_edit_operation", execute)
    same = _run(export.copy_sprite(filename=str(source), output_filename=str(source), overwrite=True))
    assert "already at" in same.summary and calls == []

    alias = tmp_path / "alias.aseprite"
    try:
        alias.hardlink_to(source)
    except OSError:
        alias = None
    if alias is not None:
        _run(export.copy_sprite(filename=str(source), output_filename=str(alias), overwrite=True))
        assert calls == []

    target = tmp_path / "copy.aseprite"
    target.write_bytes(b"old copy")
    with pytest.raises(ToolError, match="already exists"):
        _run(export.copy_sprite(filename=str(source), output_filename=str(target)))
    assert calls == []

    _run(export.copy_sprite(filename=str(source), output_filename=str(target), overwrite=True))
    assert len(calls) == 1
    operation, used_source, destination, inputs = calls[0]
    assert operation == "copy_sprite" and used_source == str(source)
    assert destination.path == target and destination.role == "output_filename"
    assert destination.version is not None and destination.version.digest == input_file(target, "old").version.digest
    assert [item.version.digest for item in inputs] == [input_file(source, "source").version.digest]


def test_frame_review_preview_conflict_and_version_checks(tmp_path, monkeypatch):
    review_dir = tmp_path / "review"
    review_dir.mkdir()
    monkeypatch.setattr(frame_review, "get_review_directory", lambda: str(review_dir))
    source = _png(tmp_path / "source.png")
    monkeypatch.setattr(frame_review, "sample_frame", _forbidden_operation)

    with pytest.raises(ToolError, match="distinct paths"):
        frame_review.prepare_frame_review(
            str(source), frame_review.FrameReviewOptions(frame_index=1, save_preview_to=str(source)), None,
        )

    alias = tmp_path / "alias.png"
    try:
        alias.hardlink_to(source)
    except OSError:
        alias = None
    if alias is not None:
        with pytest.raises(ToolError, match="distinct paths"):
            frame_review.prepare_frame_review(
                str(source), frame_review.FrameReviewOptions(frame_index=1, save_preview_to=str(alias)), None,
            )

    saved = tmp_path / "saved.png"
    saved.write_bytes(b"old")
    prepared = frame_review.prepare_frame_review(
        str(source), frame_review.FrameReviewOptions(frame_index=1, save_preview_to=str(saved)), None,
    )
    saved.write_bytes(b"external")
    with pytest.raises(ToolError, match="changed"):
        _run(frame_review.render_frame_review(prepared))
    assert saved.read_bytes() == b"external"

    saved.write_bytes(b"old")
    prepared = frame_review.prepare_frame_review(
        str(source), frame_review.FrameReviewOptions(frame_index=1, save_preview_to=str(saved)), None,
    )
    _png(source, "blue")
    with pytest.raises(ToolError, match="changed"):
        _run(frame_review.render_frame_review(prepared))
    assert saved.read_bytes() == b"old"


def test_inline_review_uses_committed_project_condition(tmp_path, monkeypatch):
    review_dir = tmp_path / "review"
    review_dir.mkdir()
    monkeypatch.setattr(frame_review, "get_review_directory", lambda: str(review_dir))
    source = _png(tmp_path / "source.png")
    prepared = frame_review.prepare_frame_review(
        str(source), frame_review.FrameReviewOptions(frame_index=1, save_preview_to=str(tmp_path / "inline.png")), None,
    )
    _png(source, "blue")
    committed = input_file(source, "filename")
    monkeypatch.setattr(frame_review, "read_frame_sample", lambda *args, **kwargs: ("sample", b"rgba", []))
    captured = []

    def fake_render(request, sample, rgba, cels, *, diagnose):
        captured.append(request.project)
        return SimpleNamespace(frame="frame", images=[], warnings=[])

    monkeypatch.setattr(frame_review, "render_frame_sample", fake_render)
    outcome = prepared.finish_inline_review(
        tmp_path, committed=True, sample=object(), error=None, project=committed,
    )
    assert outcome.write_status == "committed"
    assert captured == [committed]
    prepared.finish_inline_review(tmp_path, committed=False, sample=object(), error=None, project=prepared.project)
    assert captured[-1] == prepared.project


def test_review_after_write_refreshes_project_condition_for_preview(tmp_path, monkeypatch):
    review_dir = tmp_path / "review"
    review_dir.mkdir()
    monkeypatch.setattr(frame_review, "get_review_directory", lambda: str(review_dir))
    source = _png(tmp_path / "source.png")
    saved = tmp_path / "saved.png"
    saved.write_bytes(b"old")
    prepared = frame_review.prepare_frame_review(
        str(source), frame_review.FrameReviewOptions(frame_index=1, save_preview_to=str(saved)), None,
    )
    _png(source, "blue")
    outcome = _run(frame_review.review_after_write(prepared, "changed_on_disk"))
    assert outcome.write_status == "changed_on_disk"
    assert saved.read_bytes() != b"old"


def test_onion_skin_conflict_and_condition_checks(tmp_path, monkeypatch):
    review_dir = tmp_path / "review"
    review_dir.mkdir()
    monkeypatch.setattr(analysis, "get_review_directory", lambda: str(review_dir))
    monkeypatch.setattr(analysis, "run_operation", _forbidden_operation)
    source_png = tmp_path / "source.png"
    source_png.write_bytes(b"source")
    with pytest.raises(ToolError, match="distinct paths"):
        _run(analysis.render_onion_skin(
            filename=str(source_png), frame_index=1, save_preview_to=str(source_png),
        ))

    for mutate in ("target", "source"):
        source = tmp_path / f"source-{mutate}.aseprite"
        source.write_bytes(b"old source")
        saved = tmp_path / f"onion-{mutate}.png"
        saved.write_bytes(b"old saved")
        rendered_paths = []

        async def operation(name, arguments, result_type, *, filename=None):
            output = Path(arguments["output"])
            rendered_paths.append(output)
            _png(output, "blue")
            if mutate == "target":
                saved.write_bytes(b"external")
            else:
                source.write_bytes(b"changed source")
            return True

        monkeypatch.setattr(analysis, "run_operation", operation)
        with pytest.raises(ToolError, match="changed"):
            _run(analysis.render_onion_skin(
                filename=str(source), frame_index=1, save_preview_to=str(saved),
            ))
        assert saved.read_bytes() == (b"external" if mutate == "target" else b"old saved")
        assert rendered_paths and not rendered_paths[0].exists()


def test_contact_sheet_conflict_and_condition_checks(tmp_path, monkeypatch):
    review_dir = tmp_path / "review"
    review_dir.mkdir()
    monkeypatch.setattr(review, "get_review_directory", lambda: str(review_dir))
    first = _png(tmp_path / "a.png", "red")
    second = _png(tmp_path / "b.png", "blue")
    monkeypatch.setattr(review, "_sheet_images", _forbidden_operation)
    with pytest.raises(ToolError, match="distinct paths"):
        _run(review.review_contact_sheet(
            filenames=[str(first), str(second)], labels=["A", "B"], save_preview_to=str(first),
        ))

    alias = tmp_path / "alias.png"
    try:
        alias.hardlink_to(second)
    except OSError:
        alias = None
    if alias is not None:
        with pytest.raises(ToolError, match="distinct paths"):
            _run(review.review_contact_sheet(
                filenames=[str(first), str(second)], labels=["A", "B"], save_preview_to=str(alias),
            ))

    for mutate in ("target", "source"):
        saved = tmp_path / f"sheet-{mutate}.png"
        saved.write_bytes(b"old sheet")

        async def sheet_images(targets, staging, files):
            if mutate == "target":
                saved.write_bytes(b"external sheet")
            else:
                first.write_bytes(b"changed source")
            return [Image.new("RGBA", (2, 2), "red"), Image.new("RGBA", (2, 2), "blue")]

        monkeypatch.setattr(review, "_sheet_images", sheet_images)
        with pytest.raises(ToolError, match="changed"):
            _run(review.review_contact_sheet(
                filenames=[str(first), str(second)], labels=["A", "B"], save_preview_to=str(saved),
            ))
        assert saved.read_bytes() == (b"external sheet" if mutate == "target" else b"old sheet")
        if mutate == "source":
            _png(first, "red")


def test_windows_case_alias_is_the_same_publication_path(tmp_path, monkeypatch):
    import os
    if os.name != "nt":
        pytest.skip("Windows case-insensitive aliases only")
    source = _png(tmp_path / "Source.png")
    alias = str(source).lower()
    monkeypatch.setattr(export.AsepriteCommand, "run_command", _forbidden_batch)
    with pytest.raises(ToolError, match="distinct paths"):
        _run(export.export_frame(filename=str(source), frame_index=1, output_filename=alias))
    assert source.is_file()


@pytest.mark.parametrize("drift", [False, True])
def test_animation_pair_is_validated_and_published_together(tmp_path, monkeypatch, drift):
    project = tmp_path / "tiles.ase"
    project.write_bytes(b"project")
    main = tmp_path / "tile.gif"
    preview = tmp_path / "large.gif"
    main.write_bytes(b"old main")
    preview.write_bytes(b"old preview")
    renders = []

    async def info(filename):
        return _sprite_info()

    async def render(operation, arguments, result_type, *, filename):
        renders.append(operation)
        target, = arguments["targets"]
        Image.new("RGB", (2, 1), "blue").save(target["path"])
        Image.new("RGB", (6, 3), "blue").save(target["preview"]["path"])
        if drift:
            preview.write_bytes(b"new preview")
        return [(2, 1), (6, 3)]

    monkeypatch.setattr(export, "read_sprite_info", info)
    monkeypatch.setattr(export, "run_operation", render)
    job = export.export_animation_gifs(
        filename=str(project), start_frame=1, end_frame=1,
        targets=[export.SliceGifTarget(
            slice_name="tile", output_filename=str(main),
            preview=export.GifPreview(output_filename=str(preview), scale=3),
        )],
    )
    if drift:
        with pytest.raises(ToolError, match="preview.output_filename.*changed.*Re-read"):
            _run(job)
        assert main.read_bytes() == b"old main"
        assert preview.read_bytes() == b"new preview"
    else:
        receipt = _run(job).data
        assert receipt.files == [str(main), str(preview)]
        for artifact, path, size in zip(receipt.gif_artifacts, (main, preview), ((2, 1), (6, 3)), strict=True):
            assert artifact.filename == str(path)
            with Image.open(path) as image:
                assert image.size == size == (artifact.width, artifact.height)
    assert renders == ["export_animation_gifs"]


def test_workspace_preview_lock_and_conflict_use_suffixed_path(tmp_path, monkeypatch):
    monkeypatch.setenv("ASEPRITE_MCP_WORKSPACE", str(tmp_path))
    source = _png(tmp_path / "panel.final.png")
    args = {"filename": str(source), "save_preview_to": "./panel.final"}
    target = frame_review.resolve_save_preview_path(args["save_preview_to"])
    assert target.path == source
    assert lock_frame_review(args) == [(target.key, True)]
    with pytest.raises(ToolError, match="filename.*save_preview_to"):
        frame_review.prepare_frame_review(
            str(source), frame_review.FrameReviewOptions(frame_index=1, save_preview_to="panel.final"), None,
        )


def test_preview_rejects_final_symlink_without_following_it(tmp_path, monkeypatch):
    link = tmp_path / "alias.png"
    real = _png(tmp_path / "real.png")
    try:
        link.symlink_to(real)
    except OSError as exc:
        if exc.winerror != 1314:
            raise
        # Without SeCreateSymbolicLinkPrivilege, supply the Windows link type at the lstat boundary.
        original = Path.lstat
        monkeypatch.setattr(Path, "lstat", lambda path: (
            SimpleNamespace(st_mode=stat.S_IFLNK) if path == link else original(path)
        ))
    with pytest.raises(ToolError, match="no symlinks"):
        frame_review.resolve_save_preview_path(str(link.with_suffix("")))
