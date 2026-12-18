"""One controller process per approval store.

The lifespan's first step takes an exclusive OS lock on a file in APPROVAL_ROOT and on one beside STATE_DB_PATH, and
the process keeps them for its life; a start waits a bounded time for a held lock. The shutdown's last step waits for
the store's writes.

A deployment runs one uvicorn worker (`--workers 1`) and leaves the lock files in place.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import ExitStack, asynccontextmanager
from functools import partial
from pathlib import Path
from typing import IO

from .utils import PRIVATE_FILE_MODE, error_text
from .witness_anchor import release_lock, try_exclusive_lock

logger = logging.getLogger(__name__)

# How long a start waits for a store another process holds.
APPROVAL_LOCK_WAIT_SECONDS = 30.0
LOCK_RETRY_SECONDS = 0.25
# How long the shutdown waits for the store's writes.
APPROVAL_WRITES_WAIT_SECONDS = 15.0
# The lock file's name in APPROVAL_ROOT, and what follows the SQLite file's name in the one beside it.
LOCK_NAME = ".approval-store.lock"

# A lock file's identity, from os.stat.
_Identity = tuple[int, int] | Path
# The lock files this process holds, with their handles, open for the life of the process; those a start or a running
# lifespan of this process uses; and the guard of both.
_held: dict[_Identity, IO[bytes]] = {}
_in_use: set[_Identity] = set()
_registry = threading.Lock()


class ApprovalStoreInUse(RuntimeError):
    def __init__(self, path: Path, setting: str) -> None:
        super().__init__(
            f"the approval store is in use: {path} ({setting}) stayed locked for {APPROVAL_LOCK_WAIT_SECONDS:g} s. "
            "One controller process serves an approval store: run uvicorn with one worker (--workers 1), and stop "
            f"the other controller using this {setting} before starting this one"
        )


def lock_paths(root: str, db_path: str | None, *, resolve: bool = True) -> list[tuple[Path, str]]:
    """The store's lock files with their settings, the root's first: resolved, or with ``resolve=False`` absolute with
    links kept."""
    absolute = Path.resolve if resolve else (lambda path: Path(os.path.abspath(path)))
    paths = [(absolute(Path(root)) / LOCK_NAME, "APPROVAL_ROOT")]
    if db_path:
        db = absolute(Path(db_path))
        paths.append((db.with_name(db.name + LOCK_NAME), "STATE_DB_PATH"))
    return paths


@asynccontextmanager
async def approval_store_held(root: str, db_path: str | None) -> AsyncIterator[None]:
    """Take the store's locks this process does not hold and keep them for the life of the process; a start refused
    on one lets go of the locks it took."""
    used: list[_Identity] = []
    try:
        with ExitStack() as taken:
            new: dict[_Identity, IO[bytes]] = {}
            for path, setting in lock_paths(root, db_path):
                identity = _identity(path, setting)
                await _take(path, setting, partial(_reserve, identity))
                used.append(identity)
                if identity in _held:
                    continue
                new[identity] = handle = taken.enter_context(_opened(path, setting))
                await _take(path, setting, partial(try_exclusive_lock, handle))
                # Unlocked before its close, which the stack runs after: Windows asks for that order.
                taken.callback(release_lock, handle)
            _held.update(new)
            taken.pop_all()
        yield
    finally:
        with _registry:
            _in_use.difference_update(used)


def _cannot_open(path: Path, setting: str, exc: OSError) -> RuntimeError:
    return RuntimeError(
        f"the approval store's lock file {path} ({setting}) cannot be made or opened: {error_text(exc)}. The "
        f"controller writes in {path.parent}: {setting} goes in a directory the controller's user can write in"
    )


def _identity(path: Path, setting: str) -> _Identity:
    """The identity of the lock file at ``path``, made if need be."""
    try:
        status = os.stat(path)
    except FileNotFoundError:
        _opened(path, setting).close()
        status = os.stat(path)
    except (NotADirectoryError, PermissionError) as exc:
        raise _cannot_open(path, setting, exc) from exc
    return (status.st_dev, status.st_ino) if status.st_ino else path


def _reserve(identity: _Identity) -> bool:
    """Reserve the lock file for this start: False while another start or running lifespan of this process has it."""
    with _registry:
        if identity in _in_use:
            return False
        _in_use.add(identity)
        return True


def _opened(path: Path, setting: str) -> IO[bytes]:
    """The lock file at ``path``, made if need be; where it cannot be, a refusal naming its directory and setting."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), PRIVATE_FILE_MODE)
    except OSError as exc:
        raise _cannot_open(path, setting, exc) from exc
    return os.fdopen(descriptor, "r+b")


async def _take(path: Path, setting: str, attempt: Callable[[], bool]) -> None:
    """Return once ``attempt()`` succeeds; ApprovalStoreInUse after APPROVAL_LOCK_WAIT_SECONDS."""
    if attempt():
        return
    logger.warning(
        "%s (%s) is locked: waiting up to %g s for the approval store",
        path,
        setting,
        APPROVAL_LOCK_WAIT_SECONDS,
    )
    deadline = time.monotonic() + APPROVAL_LOCK_WAIT_SECONDS
    while not attempt():
        if time.monotonic() >= deadline:
            raise ApprovalStoreInUse(path, setting)
        await asyncio.sleep(LOCK_RETRY_SECONDS)
