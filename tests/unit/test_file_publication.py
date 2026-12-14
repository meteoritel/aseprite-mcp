"""Verified files publish beside their targets, roll back failures, and retain recovery evidence."""

import os

from mcp.server.mcpserver.exceptions import ToolError
import pytest

from aseprite_mcp.core import file_publication
from aseprite_mcp.core.file_publication import FileReplacement, publish_files

pytestmark = pytest.mark.unit


def _replacement(directory, name, content):
    source = directory / f"source-{name}"
    source.write_bytes(content)
    return FileReplacement(source, directory / name)


def test_publish_replaces_existing_files_adds_new_ones_and_cleans_staging(tmp_path):
    existing = _replacement(tmp_path, "existing.png", b"new image")
    existing.target.write_bytes(b"old image")
    added = _replacement(tmp_path, "added.mcmeta", b"new metadata")

    publish_files([existing, added])

    assert existing.target.read_bytes() == b"new image"
    assert added.target.read_bytes() == b"new metadata"
    assert existing.source.read_bytes() == b"new image"
    assert not list(tmp_path.glob(".aseprite-publish-*"))


def test_publish_failure_restores_replaced_files_and_removes_new_ones(tmp_path, monkeypatch):
    existing = _replacement(tmp_path, "existing.png", b"new image")
    existing.target.write_bytes(b"old image")
    added = _replacement(tmp_path, "added.mcmeta", b"new metadata")
    later = _replacement(tmp_path, "later.json", b"new json")
    original_replace = os.replace

    def fail_on_later(source, destination):
        if destination == later.target:
            raise OSError("later destination locked")
        return original_replace(source, destination)

    monkeypatch.setattr(file_publication.os, "replace", fail_on_later)
    with pytest.raises(ToolError) as error:
        publish_files([existing, added, later])

    assert "Could not publish export: later destination locked" in str(error.value)
    assert existing.target.read_bytes() == b"old image"
    assert not added.target.exists()
    assert not later.target.exists()
    assert not list(tmp_path.glob(".aseprite-publish-*"))


def test_failed_restore_keeps_the_backup_that_still_holds_the_old_file(tmp_path, monkeypatch):
    existing = _replacement(tmp_path, "existing.png", b"new image")
    existing.target.write_bytes(b"old image")
    added = _replacement(tmp_path, "added.mcmeta", b"new metadata")
    original_replace = os.replace

    def fail_replacement_and_restore(source, destination):
        if destination == added.target:
            raise OSError("second destination locked")
        if destination == existing.target and source.name == "previous":
            raise OSError("restore target locked")
        return original_replace(source, destination)

    monkeypatch.setattr(file_publication.os, "replace", fail_replacement_and_restore)
    with pytest.raises(ToolError) as error:
        publish_files([existing, added])

    message = str(error.value)
    assert "Recovery needed" in message and "restore target locked" in message
    assert str(existing.target) in message and "backup:" in message
    assert existing.target.read_bytes() == b"new image"
    retained = list(tmp_path.glob(".aseprite-publish-*"))
    assert len(retained) == 1 and (retained[0] / "previous").read_bytes() == b"old image"
    assert not added.target.exists()


def test_duplicate_targets_fail_before_creating_staging_directories(tmp_path):
    first = _replacement(tmp_path, "same.png", b"first")
    second = _replacement(tmp_path, "same.png", b"second")

    with pytest.raises(ToolError, match="distinct paths"):
        publish_files([first, second])

    assert not first.target.exists()
    assert not list(tmp_path.glob(".aseprite-publish-*"))
