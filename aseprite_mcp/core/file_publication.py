"""Bind publication to the actual inputs and the observed versions of its targets."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import shutil
import stat
import tempfile
from typing import BinaryIO, Literal

from mcp.server.mcpserver.exceptions import ToolError

from .contracts import ContractModel, StructuredToolError


def path_key(path: Path) -> str:
    return os.path.normcase(str(path.resolve()))


@dataclass(frozen=True, slots=True)
class FileVersion:
    identity: tuple[int, int]
    size: int
    modified_ns: int
    mode: int
    digest: bytes


@dataclass(frozen=True, slots=True)
class FileCondition:
    path: Path
    role: str
    version: FileVersion | None
    key: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "key", path_key(self.path))


@dataclass(frozen=True, slots=True)
class FileReplacement:
    source: Path
    target: FileCondition


def _metadata(info: os.stat_result) -> tuple[tuple[int, int], int, int, int]:
    if not stat.S_ISREG(info.st_mode) or not info.st_ino:
        raise ToolError("Expected a regular file with a reliable file identity")
    return (info.st_dev, info.st_ino), info.st_size, info.st_mtime_ns, stat.S_IMODE(info.st_mode)


@contextmanager
def _stable_file(path: Path, role: str) -> Iterator[tuple[BinaryIO, os.stat_result]]:
    try:
        before = path.stat()
        expected = _metadata(before)
        with path.open("rb") as stream:
            if _metadata(os.fstat(stream.fileno())) != expected:
                raise ToolError("File changed before reading")
            yield stream, before
            if _metadata(os.fstat(stream.fileno())) != expected or _metadata(path.stat()) != expected:
                raise ToolError("File changed during reading")
    except (OSError, ToolError) as exc:
        raise ToolError(f"Cannot verify {role} '{path}': {exc}. Re-read the file before retrying.") from exc


def read_file(path: Path, role: str) -> tuple[FileCondition, bytes]:
    """Decode or copy from the same bytes that identify the input version."""
    with _stable_file(path, role) as (stream, info):
        content = stream.read()
    version = FileVersion(*_metadata(info), hashlib.sha256(content).digest())
    return FileCondition(path, role, version), content


def input_file(path: Path, role: str) -> FileCondition:
    with _stable_file(path, role) as (stream, info):
        digest = hashlib.file_digest(stream, "sha256").digest()
    return FileCondition(path, role, FileVersion(*_metadata(info), digest))


def observe_target(path: Path, role: str, *, overwrite: bool = True) -> FileCondition:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return FileCondition(path, role, None)
    except OSError as exc:
        raise ToolError(f"Cannot inspect {role} '{path}': {exc}") from exc
    if not stat.S_ISREG(info.st_mode):
        raise ToolError(f"Expected a regular target file for {role} (no symlinks): '{path}'")
    if not overwrite:
        raise ToolError(f"{role} already exists: {path}; pass overwrite=true to replace it")
    return input_file(path, role)


def existing_target(path: Path, role: str = "filename") -> FileCondition:
    target = observe_target(path, role)
    if target.version is None:
        raise ToolError(f"{role} '{path}' not found. Re-read the project before retrying.")
    return target


def check_paths(inputs: Sequence[FileCondition], outputs: Sequence[FileCondition]) -> None:
    """Repeated reads are valid. A write must own its path and file identity."""
    by_key: dict[str, FileCondition] = {}
    by_identity: dict[tuple[int, int], FileCondition] = {}

    def register(item: FileCondition) -> None:
        by_key[item.key] = item
        if item.version is not None:
            by_identity[item.version.identity] = item

    def conflict(left: FileCondition, right: FileCondition) -> None:
        raise ToolError(
            f"Publication requires distinct paths: {left.role} '{left.path}' conflicts with {right.role} '{right.path}'"
        )

    for source in inputs:
        register(source)
    for target in outputs:
        other = by_key.get(target.key)
        if other is None and target.version is not None:
            other = by_identity.get(target.version.identity)
        if other is not None:
            conflict(other, target)
        register(target)

    for target in outputs:
        for parent in Path(target.key).parents:
            if str(parent) in by_key:
                conflict(by_key[str(parent)], target)


def verify_files(conditions: Sequence[FileCondition]) -> None:
    for item in conditions:
        if item.version is None:
            current = observe_target(item.path, item.role)
        else:
            current = input_file(item.path, item.role)
        if current != item:
            raise ToolError(f"{item.role} '{item.path}' changed. Re-read the file before retrying.")


def verify_target(target: FileCondition) -> None:
    if observe_target(target.path, target.role) != target:
        raise ToolError(f"{target.role} '{target.path}' changed. Re-read the file before retrying.")


class FileRecovery(ContractModel):
    target: str
    applied: bool = False
    restored: bool = False
    backup: str | None = None
    error: str | None = None


class PublicationFailure(ContractModel):
    write_status: Literal["not_started", "restored", "recovery_required"]
    stage: Literal["prepare", "preflight", "commit", "confirm"]
    target: str | None
    files: list[FileRecovery]


@dataclass(frozen=True, slots=True)
class _PreparedReplacement:
    target: FileCondition
    staged: Path
    product: FileCondition
    backup: FileCondition | None
    recovery: FileRecovery


def _verified_copy(source: FileCondition, destination: Path) -> FileCondition:
    expected = source.version
    verify_target(source)
    shutil.copyfile(source.path, destination)
    destination.chmod(expected.mode)
    copy = input_file(destination, "backup")
    if copy.version.digest != expected.digest or copy.version.mode != expected.mode:
        verify_target(source)
        raise ToolError(f"Cannot verify backup for '{source.path}'")
    return copy


def _prepare(item: FileReplacement, directory: Path, recovery: FileRecovery) -> _PreparedReplacement:
    target = item.target
    staged = directory / "new"
    shutil.copyfile(item.source, staged)
    backup = None
    if target.version is not None:
        backup = _verified_copy(target, directory / "previous")
        staged.chmod(target.version.mode)

    # Identify the product before exposing its name to other processes.
    product = FileCondition(target.path, target.role, input_file(staged, "staged file").version)
    return _PreparedReplacement(target, staged, product, backup, recovery)


def _install(record: _PreparedReplacement) -> None:
    verify_target(record.target)
    if record.target.version is not None:
        os.replace(record.staged, record.target.path)
        return
    try:
        os.link(record.staged, record.target.path)
    except FileExistsError as exc:
        raise ToolError(f"{record.target.role} appeared at '{record.target.path}'. Re-read before retrying.") from exc
    except (OSError, NotImplementedError) as exc:
        raise ToolError(f"Exclusive publication failed for '{record.target.path}': {exc}") from exc


def _restore(record: _PreparedReplacement) -> None:
    path = record.target.path
    if record.backup is None:
        verify_target(record.product)
        path.unlink()
    else:
        restored = _verified_copy(record.backup, record.backup.path.parent / "restore")
        verify_target(record.product)
        os.replace(restored.path, path)
        verify_target(FileCondition(path, record.target.role, restored.version))
    record.recovery.restored = True


def publish_files(
    replacements: Sequence[FileReplacement], *, inputs: Sequence[FileCondition] = (),
) -> list[FileCondition]:
    targets = [item.target for item in replacements]
    check_paths(inputs, targets)
    reports = [FileRecovery(target=str(item.path)) for item in targets]
    prepared: list[_PreparedReplacement] = []
    directories: dict[Path, tempfile.TemporaryDirectory] = {}
    retained: set[Path] = set()
    active = None
    stage = "prepare"
    try:
        for item, report in zip(replacements, reports, strict=True):
            active = report
            parent = item.target.path.parent
            parent.mkdir(parents=True, exist_ok=True)
            # Explicit cleanup handles read-only files without collecting retained backups at exit.
            staging = tempfile.TemporaryDirectory(prefix=".aseprite-publish-", dir=parent, delete=False)
            directory = Path(staging.name)
            directories[directory] = staging
            prepared.append(_prepare(item, directory, report))

        stage = "preflight"
        active = None
        verify_files(inputs)
        for record in prepared:
            active = record.recovery
            verify_target(record.target)

        for record in prepared:
            active = record.recovery
            stage = "commit"
            verify_files(inputs)
            _install(record)
            active.applied = True
            stage = "confirm"
            verify_target(record.product)
        return [record.product for record in prepared]
    except (OSError, ToolError) as exc:
        if active is not None:
            active.error = str(exc)
        status = "not_started"
        errors = []
        for record in reversed(prepared):
            report = record.recovery
            if not report.applied:
                continue
            status = "restored"
            try:
                _restore(record)
            except (OSError, ToolError) as failure:
                report.error = str(failure)
                detail = f"{report.target}: {failure}"
                if record.backup is not None:
                    try:
                        verify_target(record.backup)
                    except ToolError as unavailable:
                        report.error += f"; backup unavailable: {unavailable}"
                        detail = f"{report.target}: {report.error}"
                    else:
                        retained.add(record.backup.path.parent)
                        report.backup = str(record.backup.path)
                        detail += f"; backup: {report.backup}"
                errors.append(detail)

        message = f"Could not publish export: {exc}"
        if errors:
            status = "recovery_required"
            message += ". Recovery needed: " + "; ".join(errors)
        payload = PublicationFailure(
            write_status=status, stage=stage, target=active.target if active else None, files=reports,
        )
        raise StructuredToolError(message, payload) from exc
    finally:
        for directory, staging in directories.items():
            if directory not in retained:
                staging.cleanup()
