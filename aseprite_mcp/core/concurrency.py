"""Per-file async read/write scheduling for concurrent MCP tool calls."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from contextvars import ContextVar
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .commands import reject_traversal
from .image_read import is_raster_image
from .state import get_active_file, preview_png_path, resolve_path

if TYPE_CHECKING:
    from .frame_review import EditReview


type ResourceLocks = list[tuple[str, bool]]
type LockPlanner = Callable[[Mapping[str, Any]], ResourceLocks]

_GLOBAL_KEY = "__global__"
_PREVIEW_KEY = "__preview__"
_INVALID_KEY = "__invalid__"


class _AsyncRWLock:
    """FIFO readers-writer lock with cancellation-safe waiter cleanup."""

    def __init__(self) -> None:
        self._readers = 0
        self._writer = False
        self._waiters: deque[tuple[bool, asyncio.Future[None]]] = deque()

    def _can_grant(self, is_write: bool) -> bool:
        if is_write:
            return not self._writer and self._readers == 0
        return not self._writer

    async def acquire(self, is_write: bool) -> None:
        if not self._waiters and self._can_grant(is_write):
            if is_write:
                self._writer = True
            else:
                self._readers += 1
            return

        loop = asyncio.get_running_loop()
        future: asyncio.Future[None] = loop.create_future()
        entry = (is_write, future)
        self._waiters.append(entry)
        try:
            await future
        except BaseException:
            if future.done() and not future.cancelled():
                self.release(is_write)
            else:
                try:
                    self._waiters.remove(entry)
                except ValueError:
                    pass
                self._wake_waiters()
            raise

    def release(self, is_write: bool) -> None:
        if is_write:
            self._writer = False
        else:
            self._readers -= 1
        self._wake_waiters()

    def _wake_waiters(self) -> None:
        while self._waiters:
            is_write, future = self._waiters[0]
            if future.cancelled():
                self._waiters.popleft()
                continue
            if is_write:
                if not self._writer and self._readers == 0:
                    self._waiters.popleft()
                    self._writer = True
                    future.set_result(None)
                break
            if self._writer:
                break
            self._waiters.popleft()
            self._readers += 1
            future.set_result(None)


def _canonical_key(raw_path: str, *, allow_active: bool = True, native_default: bool = False) -> str:
    if raw_path:
        if reject_traversal(raw_path):
            return _INVALID_KEY
        resolved = resolve_path(raw_path)
        if native_default and not Path(resolved).suffix:
            resolved = str(Path(resolved).with_suffix(".aseprite"))
        return os.path.normcase(str(Path(resolved).resolve()))
    if allow_active:
        active = get_active_file()
        return os.path.normcase(str(Path(active).resolve())) if active else _GLOBAL_KEY
    return ""


def _merge_locks(entries: list[tuple[str, bool]]) -> list[tuple[str, bool]]:
    merged: dict[str, bool] = {}
    for key, is_write in entries:
        if not key or key == _INVALID_KEY:
            continue
        merged[key] = merged.get(key, False) or is_write
    return sorted(merged.items(), key=lambda item: item[0])


def _preview_lock(raw_path: str) -> tuple[str, bool]:
    key = _canonical_key(raw_path, allow_active=False)
    if key and key != _INVALID_KEY:
        key = os.path.normcase(preview_png_path(key))
    return key, True


def lockless(args: Mapping[str, Any]) -> ResourceLocks:
    return []


def lock_preview_service(args: Mapping[str, Any]) -> ResourceLocks:
    return [(_PREVIEW_KEY, True)]


def lock_read(args: Mapping[str, Any]) -> ResourceLocks:
    return _merge_locks([(_canonical_key(args["filename"]), False)])


def lock_write(args: Mapping[str, Any]) -> ResourceLocks:
    return _merge_locks([(_canonical_key(args["filename"]), True)])


def lock_create(args: Mapping[str, Any]) -> ResourceLocks:
    return _merge_locks([
        (_canonical_key(args["filename"], allow_active=False, native_default=True), True),
    ])


def lock_atlas_create(args: Mapping[str, Any]) -> ResourceLocks:
    return _merge_locks([
        (_canonical_key(args["filename"], allow_active=False, native_default=True), True),
        (_canonical_key(args["image_path"], allow_active=False), False),
    ])


def lock_frame_review(args: Mapping[str, Any]) -> ResourceLocks:
    return _merge_locks([
        (_canonical_key(args["filename"]), False),
        _preview_lock(args["save_preview_to"]),
    ])


def lock_contact_sheet(args: Mapping[str, Any]) -> ResourceLocks:
    filenames = args["filenames"]
    if filenames:
        sources = [(_canonical_key(filename, allow_active=False), False) for filename in filenames]
    else:
        sources = [(_canonical_key(args["filename"]), False)]
    return _merge_locks([*sources, _preview_lock(args["save_preview_to"])])


def lock_timeline_merge(args: Mapping[str, Any]) -> ResourceLocks:
    sources = [(_canonical_key(source.filename, allow_active=False), False) for source in args["sources"]]
    return _merge_locks([*sources, *lock_create(args)])


def lock_layer_copy(args: Mapping[str, Any]) -> ResourceLocks:
    return _merge_locks([
        (_canonical_key(args["source_filename"]), False),
        (_canonical_key(args["target_filename"], allow_active=False), True),
    ])


def _lock_edit_with_source(args: Mapping[str, Any], source_path: str) -> ResourceLocks:
    return _merge_locks([
        (_canonical_key(args["filename"]), True),
        (_canonical_key(source_path, allow_active=False), False),
    ])


def lock_panel(args: Mapping[str, Any]) -> ResourceLocks:
    return _lock_edit_with_source(args, args["source_filename"])


def lock_image_import(args: Mapping[str, Any]) -> ResourceLocks:
    return _lock_edit_with_source(args, args["image_path"])


def lock_edit_review(args: Mapping[str, Any]) -> ResourceLocks:
    locks = [(_canonical_key(args["filename"]), True)]
    review: EditReview | None = args["review"]
    if review is not None:
        locks.append(_preview_lock(review.save_preview_to))
    return _merge_locks(locks)


def lock_export(args: Mapping[str, Any]) -> ResourceLocks:
    locks = [(_canonical_key(args["filename"]), False)]
    for field in ("output_filename", "output_directory", "data_filename"):
        if target := args.get(field):
            locks.append((_canonical_key(target, allow_active=False), True))
    return _merge_locks(locks)


def lock_gui_sprite_export(args: Mapping[str, Any]) -> ResourceLocks:
    root = Path(resolve_path(args["output_directory"]))
    outputs = [path for target in args["targets"] for path in target.output_paths(root)]
    return _merge_locks(lock_read(args) + _artifact_keys(outputs, read_only=args["dry_run"]))


def lock_plant_review(args: Mapping[str, Any]) -> ResourceLocks:
    locks = [
        (_canonical_key(args["filename"]), False),
        _preview_lock(args["save_preview_to"]),
    ]
    resource_root = args.get("resource_root")
    if resource_root:
        locks.append((_canonical_key(resource_root, allow_active=False), False))
    return _merge_locks(locks)


def lock_model_create(args: Mapping[str, Any]) -> ResourceLocks:
    locks = lock_create(args)
    if model_path := args.get("model_path"):
        locks.append((_canonical_key(model_path, allow_active=False), False))
    for root in args.get("resource_roots") or ():
        locks.append((_canonical_key(root, allow_active=False), False))
    return _merge_locks(locks)


def lock_model_update(args: Mapping[str, Any]) -> ResourceLocks:
    locks: ResourceLocks = [(_canonical_key(args["filename"]), True)]
    if model_path := args.get("model_path"):
        locks.append((_canonical_key(model_path, allow_active=False), False))
    for root in args.get("resource_roots") or ():
        locks.append((_canonical_key(root, allow_active=False), False))
    return _merge_locks(locks)


def _model_texture_locks(textures: Mapping[str, Any] | None) -> tuple[ResourceLocks, bool, bool]:
    if not textures:
        return [], False, False
    png_locks: ResourceLocks = []
    has_native = False
    all_png = True
    for binding in textures.values():
        png_path = getattr(binding, "png_path", None)
        if png_path is not None:
            png_locks.append((_canonical_key(png_path, allow_active=False), False))
        else:
            all_png = False
        if getattr(binding, "slice_name", None) is not None or getattr(binding, "group", None) is not None:
            has_native = True
    return png_locks, has_native, all_png


def lock_model_review(args: Mapping[str, Any]) -> ResourceLocks:
    locks: ResourceLocks = [_preview_lock(args["save_preview_to"])]
    model_path = args.get("model_path")
    filename = args.get("filename", "")
    png_locks, has_native_override, all_png = _model_texture_locks(args.get("textures"))
    locks.extend(png_locks)
    if filename or (not model_path and not all_png) or has_native_override:
        locks.append((_canonical_key(filename), False))
    if model_path:
        locks.append((_canonical_key(model_path, allow_active=False), False))
    for root in args.get("resource_roots") or ():
        locks.append((_canonical_key(root, allow_active=False), False))
    return _merge_locks(locks)


def lock_model_export(args: Mapping[str, Any]) -> ResourceLocks:
    filename = args.get("filename", "")
    png_locks, has_native_override, all_png = _model_texture_locks(args.get("textures"))
    locks: ResourceLocks = list(png_locks)
    if filename or not all_png or has_native_override:
        locks.append((_canonical_key(filename), False))
    return _merge_locks(locks)


def lock_minecraft_texture(args: Mapping[str, Any]) -> ResourceLocks:
    target = _canonical_key(args["output_filename"], allow_active=False)
    if not target.endswith(".png"):
        target += ".png"
    write = not args["dry_run"]
    return _merge_locks([*lock_read(args), (target, write), (target + ".mcmeta", write)])


def lock_slice_textures(args: Mapping[str, Any]) -> ResourceLocks:
    root = Path(resolve_path(args["output_directory"]))
    targets = [root / f"{name}.png" for name in args["slice_names"]]
    if args["emit_mcmeta"] == "always":
        targets += [path.with_suffix(".png.mcmeta") for path in targets]
    return _merge_locks(lock_read(args) + _artifact_keys(targets, read_only=args["dry_run"], sidecars=True))


def lock_group_sprite_export(args: Mapping[str, Any]) -> ResourceLocks:
    return _merge_locks([
        (_canonical_key(args["filename"]), False),
        *((_canonical_key(target.output_filename, allow_active=False), True) for target in args["targets"]),
    ])


def lock_animation_gif_export(args: Mapping[str, Any]) -> ResourceLocks:
    locks = lock_group_sprite_export(args)
    for target in args["targets"]:
        if target.preview is not None:
            locks.append((_canonical_key(target.preview.output_filename, allow_active=False), True))
    return _merge_locks(locks)


def lock_sprite_copy(args: Mapping[str, Any]) -> ResourceLocks:
    return _merge_locks([
        (_canonical_key(args["filename"]), False),
        (_canonical_key(args["output_filename"], allow_active=False, native_default=True), True),
    ])


def lock_palette_extraction(args: Mapping[str, Any]) -> ResourceLocks:
    source = _canonical_key(args["filename"])
    writes_project = not is_raster_image(source)
    return _merge_locks([(source, writes_project)])


class ResourceLockManager:
    """Manage per-resource RW locks with automatic cleanup of idle entries."""

    def __init__(self) -> None:
        self._locks: dict[str, _AsyncRWLock] = {}
        self._refs: dict[str, int] = {}

    def busy(self, plan: ResourceLocks) -> bool:
        return any(key in self._locks for key, _ in plan)

    def _borrow(self, key: str) -> _AsyncRWLock:
        lock = self._locks.get(key)
        if lock is None:
            lock = _AsyncRWLock()
            self._locks[key] = lock
        self._refs[key] = self._refs.get(key, 0) + 1
        return lock

    def _return(self, key: str) -> None:
        remaining = self._refs[key] - 1
        if remaining <= 0:
            self._refs.pop(key, None)
            self._locks.pop(key, None)
        else:
            self._refs[key] = remaining

    @asynccontextmanager
    async def acquire(self, plan: ResourceLocks):
        acquired: list[tuple[str, _AsyncRWLock, bool]] = []
        try:
            for key, is_write in plan:
                lock = self._borrow(key)
                try:
                    await lock.acquire(is_write)
                except BaseException:
                    self._return(key)
                    raise
                acquired.append((key, lock, is_write))
            yield
        finally:
            for key, lock, is_write in reversed(acquired):
                lock.release(is_write)
                self._return(key)


class ExpandedPlan(Exception):
    """Retry a read-only preparation when more resources must be acquired in order."""

    def __init__(self, plan: ResourceLocks):
        self.plan = plan


_schedule = ContextVar[tuple[ResourceLockManager, ResourceLocks, AsyncExitStack] | None]("schedule", default=None)


@asynccontextmanager
async def scheduled_resources(manager: ResourceLockManager, plan: ResourceLocks):
    async with manager.acquire(plan), AsyncExitStack() as additions:
        token = _schedule.set((manager, plan, additions))
        try:
            yield
        finally:
            _schedule.reset(token)


def _artifact_keys(paths: list[Path], *, read_only: bool, sidecars: bool = False) -> ResourceLocks:
    requested = [(os.path.normcase(str(path.resolve())), not read_only) for path in paths]
    if sidecars:
        requested.extend(
            (os.path.normcase(str(Path(str(path) + ".mcmeta").resolve())), False)
            for path in paths if path.suffix.lower() == ".png"
        )
    return requested


async def reserve_artifacts(paths: list[Path], *, read_only: bool = False, sidecars: bool = False) -> None:
    """Extend the current call's locks before sampling or publication, without waiting out of order."""
    schedule = _schedule.get()
    if schedule is None:
        return

    manager, current, additions = schedule
    requested = _artifact_keys(paths, read_only=read_only, sidecars=sidecars)
    complete = _merge_locks(current + requested)
    if complete == current:
        return

    held = dict(current)
    additional = [(key, write) for key, write in complete if key not in held]
    upgrade = any(write and held.get(key) is False for key, write in complete)
    if upgrade or manager.busy(additional):
        raise ExpandedPlan(complete)

    # No competing owner or waiter. Acquiring uncontended locks does not suspend the task.
    await additions.enter_async_context(manager.acquire(additional))
    _schedule.set((manager, complete, additions))
