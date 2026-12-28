"""Per-file async read/write scheduling for concurrent MCP tool calls."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable, Iterable, Mapping
from contextlib import ExitStack, asynccontextmanager
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .commands import reject_traversal
from .image_read import is_raster_image
from .state import bind_active_file, get_active_file, prepare_filename, preview_png_path, resolve_path, set_active_file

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

    def try_acquire(self, is_write: bool) -> bool:
        if self._waiters or not self._can_grant(is_write):
            return False
        if is_write:
            self._writer = True
        else:
            self._readers += 1
        return True

    async def acquire(self, is_write: bool) -> None:
        if self.try_acquire(is_write):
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


def lock_palette_extraction(args: Mapping[str, Any]) -> ResourceLocks:
    source = _canonical_key(args["filename"])
    writes_project = not is_raster_image(source)
    return _merge_locks([(source, writes_project)])


class ResourceLockManager:
    """Manage per-resource RW locks with automatic cleanup of idle entries."""

    def __init__(self) -> None:
        self._locks: dict[str, _AsyncRWLock] = {}
        self._refs: dict[str, int] = {}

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
        with ExitStack() as stack:
            for key, write in _merge_locks(plan):
                lock = self._borrow(key)
                stack.callback(self._return, key)
                await lock.acquire(write)
                stack.callback(lock.release, write)
            yield

    @asynccontextmanager
    async def prepare[T](self, discover: Callable[[Reservation], Awaitable[T]]):
        """Retry only read-only discovery. Never repeat work performed after yield."""
        plan: ResourceLocks = []
        with bind_active_file():
            while True:
                async with self.acquire(plan):
                    with ExitStack() as additions:
                        reservation = Reservation(self, plan, additions)
                        try:
                            prepared = await discover(reservation)
                        except _Reacquire as retry:
                            plan = retry.plan
                            continue
                        if reservation.anchor is not None:
                            set_active_file(reservation.anchor)
                        yield prepared
                        return


class _Reacquire(Exception):
    def __init__(self, plan: ResourceLocks):
        self.plan = plan


class Reservation:
    """Claim paths during discovery without waiting while holding out-of-order locks."""

    def __init__(self, manager: ResourceLockManager, plan: ResourceLocks, stack: ExitStack):
        self._manager = manager
        self._held = dict(plan)
        self._stack = stack
        self.anchor: str | None = None

    def source(self, filename: str, *, anchor: bool = True, write: bool = False) -> str:
        path = prepare_filename(filename, must_exist=False, anchor=False)
        if write:
            self.reserve(writes=[Path(path)])
        else:
            self.reserve(reads=[Path(path)])
        source = prepare_filename(path, anchor=False)
        if filename and anchor:
            self.anchor = source
        return source

    def reserve(self, *, reads: Iterable[Path] = (), writes: Iterable[Path] = ()) -> None:
        requested = path_locks(reads=reads, writes=writes)
        for key, write in _merge_locks(requested):
            if key in self._held:
                if write and not self._held[key]:
                    raise _Reacquire(_merge_locks([*self._held.items(), *requested]))
                continue

            lock = self._manager._borrow(key)
            self._stack.callback(self._manager._return, key)
            if not lock.try_acquire(write):
                raise _Reacquire(_merge_locks([*self._held.items(), *requested]))
            self._stack.callback(lock.release, write)
            self._held[key] = write


def path_locks(*, reads: Iterable[Path] = (), writes: Iterable[Path] = ()) -> ResourceLocks:
    entries = [(os.path.normcase(str(path.resolve())), False) for path in reads]
    entries.extend((os.path.normcase(str(path.resolve())), True) for path in writes)
    return entries


resource_locks = ResourceLockManager()
