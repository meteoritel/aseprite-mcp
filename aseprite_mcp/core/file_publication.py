"""Publish verified files beside their destinations and restore failed replacements."""

from dataclasses import dataclass
import os
from pathlib import Path
from collections.abc import Sequence
import shutil
import tempfile

from mcp.server.mcpserver.exceptions import ToolError


@dataclass(frozen=True, slots=True)
class FileReplacement:
    source: Path
    target: Path


@dataclass(frozen=True, slots=True)
class _PreparedReplacement:
    directory: Path
    replacement: Path
    backup: Path
    target: Path
    existed: bool


def require_distinct_paths(paths: Sequence[Path]) -> None:
    seen = set()
    for path in paths:
        key = os.path.normcase(str(path.resolve()))
        if key in seen:
            raise ToolError(f"Export outputs must have distinct paths: {path}")
        seen.add(key)


def publish_files(replacements: Sequence[FileReplacement]) -> None:
    require_distinct_paths([item.target for item in replacements])
    prepared: list[_PreparedReplacement] = []
    applied: list[_PreparedReplacement] = []
    retained = set()
    try:
        for item in replacements:
            item.target.parent.mkdir(parents=True, exist_ok=True)
            directory = Path(tempfile.mkdtemp(prefix=".aseprite-publish-", dir=item.target.parent))
            record = _PreparedReplacement(
                directory=directory,
                replacement=directory / "new",
                backup=directory / "previous",
                target=item.target,
                existed=item.target.exists(),
            )
            prepared.append(record)
            shutil.copyfile(item.source, record.replacement)
            if record.existed:
                shutil.copyfile(item.target, record.backup)
        for record in prepared:
            os.replace(record.replacement, record.target)
            applied.append(record)
    except OSError as exc:
        recovery = []
        for record in reversed(applied):
            try:
                if record.existed:
                    os.replace(record.backup, record.target)
                else:
                    record.target.unlink()
            except OSError as restore_error:
                retained.add(record.directory)
                recovery.append(f"'{record.target}': {restore_error}; backup: {record.backup}")
        detail = " Recovery needed: " + "; ".join(recovery) if recovery else ""
        raise ToolError(f"Could not publish export: {exc}.{detail}") from exc
    finally:
        for record in prepared:
            if record.directory not in retained:
                shutil.rmtree(record.directory)
