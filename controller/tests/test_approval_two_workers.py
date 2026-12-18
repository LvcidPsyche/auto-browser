"""Test approval-store locking, shutdown waits, and startup validation."""

from __future__ import annotations

import ast
import asyncio
import errno
import json
import logging
import os
import re
import signal
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from tests.test_graceful_shutdown import _start_lines

CONTROLLER = Path(__file__).resolve().parents[1]
DOCKERFILE = CONTROLLER / "Dockerfile"
# How long a process may take to start, or to fail: the app's import alone takes seconds on a slow runner.
START_LIMIT_SECONDS = 90.0
# How long a refused start may take to give up: the start, then the wait for the store (APPROVAL_LOCK_WAIT_SECONDS).
REFUSAL_LIMIT_SECONDS = START_LIMIT_SECONDS + 60.0
# The wait for the store in this process's own refused starts.
SHORT_WAIT_SECONDS = 0.5
# What the child's log says: uvicorn's lines once the lifespan has started and once it has ended; the store's lines
# while a start waits for it and when it gives up; the writer's lines once its lifespan has ended, once its held write
# has begun and once it has cancelled the request.
STARTED = "Application startup complete."
SHUT_DOWN = "Application shutdown complete."
WAITING = "waiting up to"
REFUSED = "the approval store is in use"
LIFESPAN_ENDED = "lifespan ended"
WRITING = "writing"
CANCELLED = "cancelled"
EXITED = "exited"
# How long a child's held write runs in its worker thread.
WRITE_HELD_SECONDS = 2.0
# The store's two waits in the restart test's children, divided by this (their order kept), and the share of the
# shutdown's wait for the store's writes that the slow write there takes.
WAITS_DIVIDED_BY = 3
SLOW_WRITE_SHARE = 0.8
# The signal that stops a controller: on Windows CTRL_BREAK_EVENT, sent to a child in a process group of its own.
STOP_SIGNAL = getattr(signal, "CTRL_BREAK_EVENT" if sys.platform == "win32" else "SIGTERM", None)
EXTENDED_PREFIX = "\\\\?\\"
WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="the \\\\?\\ prefix is a Windows path's")

# Run uvicorn in a subprocess. A line on stdin ends the lifespan and EOF ends the process.
# A failed startup exits with uvicorn's status 3.
# Given a directory, the process takes it as the CLI sandbox's protected root, where the lifespan makes the
# controller's own temp directory (Linux).
CONTROLLER_PROCESS = """
import sys, threading
import uvicorn

if len(sys.argv) > 1:
    import app.cli_sandbox
    app.cli_sandbox.PROTECTED_ROOT = sys.argv[1]
server = uvicorn.Server(uvicorn.Config("app.main:app", host="127.0.0.1", port=0, lifespan="on"))
threading.Thread(target=lambda: (sys.stdin.readline(), setattr(server, "should_exit", True)), daemon=True).start()
server.run()
if server.started:
    sys.stdin.read()
sys.exit(0 if server.started else 3)
"""

# The controller's real store in a child process, the manager's start being the store's own and the other services
# stubbed (as in _in_this_process).
STUBBED_SERVICES = """
from unittest.mock import AsyncMock, patch

from app import main

store = main.manager.approvals
patch.object(main.manager, "startup", new=store.startup).start()
patch.object(main.manager, "list_sessions", new=AsyncMock(return_value=[])).start()
for service in (main.job_queue, main.cron_service, main.maintenance):
    patch.object(service, "startup", new=AsyncMock()).start()
for service in (main.manager, main.job_queue, main.cron_service, main.maintenance):
    patch.object(service, "shutdown", new=AsyncMock()).start()
"""

# The store's two waits in a child, divided by WAITS_DIVIDED_BY.
SHORTER_WAITS = f"""
from app import approval_store_lock, main

approval_store_lock.APPROVAL_LOCK_WAIT_SECONDS /= {WAITS_DIVIDED_BY}
main.APPROVAL_WRITES_WAIT_SECONDS /= {WAITS_DIVIDED_BY}
"""

# The lifespan with the real store: a request is cancelled while its arguments write runs in a worker thread for the
# seconds given.
WRITER_PROCESS = (
    STUBBED_SERVICES
    + """
import asyncio, sys, threading, time

from app import approval_backends
from app.models import BrowserActionDecision

write = approval_backends.atomic_write_text
writing = threading.Event()


def held_write(*args, **kwargs):
    writing.set()
    time.sleep(float(sys.argv[1]))
    write(*args, **kwargs)


async def scenario():
    action = BrowserActionDecision(action="click", reason="Pay", element_id="op-pay", risk_category="payment")
    async with main.lifespan(main.app):
        with patch.object(approval_backends, "atomic_write_text", held_write):
            request = asyncio.create_task(
                store.create_or_reuse_pending(session_id="s1", kind="payment", reason="Pay", action=action, arguments="{}")
            )
            while not writing.is_set():
                await asyncio.sleep(0.01)
            request.cancel()
            await asyncio.gather(request, return_exceptions=True)
    print("lifespan ended", flush=True)


asyncio.run(scenario())
"""
)

# With SQLite primary, cancel an approval request during its file write, then exit the lifespan.
RECORD_WRITER_PROCESS = (
    STUBBED_SERVICES
    + """
import asyncio, sys, threading, time

from app import approval_backends
from app.models import BrowserActionDecision

write = approval_backends.FileApprovalStore._write_sync
writing = threading.Event()


def held_write(self, approval):
    if approval.status == "approved":
        writing.set()
        time.sleep(float(sys.argv[1]))
    write(self, approval)


async def scenario():
    action = BrowserActionDecision(action="click", reason="Pay", element_id="op-pay", risk_category="payment")
    async with main.lifespan(main.app):
        record = await store.create_or_reuse_pending(session_id="s1", kind="payment", reason="Pay", action=action)
        print("approval", record.id, flush=True)
        patch.object(approval_backends.FileApprovalStore, "_write_sync", held_write).start()
        request = asyncio.create_task(store.approve(record.id))
        while not writing.is_set():
            await asyncio.sleep(0.01)
        request.cancel()
    print("lifespan ended", flush=True)


asyncio.run(scenario())
"""
)

# Run uvicorn with a request that writes arguments in a worker thread for the seconds given.
# With "cancelled", cancel the request once the write begins.
# with "at-shutdown", the shutdown's first step begins the request and returns once the write has begun.
SIGNALLED_PROCESS = (
    STUBBED_SERVICES
    + """
import asyncio, sys, threading, time

import uvicorn

from app import approval_backends
from app.models import BrowserActionDecision

write = approval_backends.atomic_write_text
writing = threading.Event()
mode = sys.argv[2] if len(sys.argv) > 2 else ""
requests = []


def held_write(*args, **kwargs):
    writing.set()
    print("writing", flush=True)
    time.sleep(float(sys.argv[1]))
    write(*args, **kwargs)


async def written_to():
    while not writing.is_set():
        await asyncio.sleep(0.01)


async def cancelled_once_writing(request):
    await written_to()
    request.cancel()
    await asyncio.gather(request, return_exceptions=True)
    print("cancelled", flush=True)


async def begin_the_request():
    patch.object(approval_backends, "atomic_write_text", held_write).start()
    action = BrowserActionDecision(action="click", reason="Pay", element_id="op-pay", risk_category="payment")
    requests.append(
        asyncio.create_task(
            store.create_or_reuse_pending(session_id="s1", kind="payment", reason="Pay", action=action, arguments="{}")
        )
    )
    if mode == "cancelled":
        requests.append(asyncio.create_task(cancelled_once_writing(requests[0])))
    elif mode == "at-shutdown":
        await written_to()


patch.object(main.maintenance, "shutdown" if mode == "at-shutdown" else "startup", new=begin_the_request).start()
uvicorn.Server(uvicorn.Config("app.main:app", host="127.0.0.1", port=0, lifespan="on")).run()
"""
)

# Two lifespans in a row in one process, in two event loops, with the real store, SQLite primary: an
# operator's approve runs as the first ends, its record's file half held for the seconds given; the second decides two
# approvals at once.
ROW_PROCESS = (
    STUBBED_SERVICES
    + """
import asyncio, sys, threading, time

from app import approval_backends
from app.models import BrowserActionDecision

write = approval_backends.FileApprovalStore._write_sync
writing = threading.Event()
held = []


def held_write(self, approval):
    if approval.id in held and approval.status == "approved":
        writing.set()
        time.sleep(float(sys.argv[1]))
    write(self, approval)


async def pending(n):
    action = BrowserActionDecision(action="click", reason="Pay", element_id=f"op-pay-{n}", risk_category="payment")
    return (await store.create_or_reuse_pending(session_id="s1", kind="payment", reason="Pay", action=action)).id


async def first():
    async with main.lifespan(main.app):
        approvals = [await pending(n) for n in range(3)]
        print("approvals", *approvals, flush=True)
        held.append(approvals[0])
        request = asyncio.create_task(store.approve(approvals[0]))
        while not writing.is_set():
            await asyncio.sleep(0.01)
    return approvals


async def second(approvals):
    async with main.lifespan(main.app):
        decided = await asyncio.gather(store.approve(approvals[1]), store.reject(approvals[2]), return_exceptions=True)
        print("decided", [getattr(result, "status", repr(result)) for result in decided], flush=True)


patch.object(approval_backends.FileApprovalStore, "_write_sync", held_write).start()
asyncio.run(second(asyncio.run(first())))
"""
)


class _Child:
    def __init__(self, process: subprocess.Popen, log: Path) -> None:
        self.process = process
        self.log = log

    def text(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace")

    def first_of(self, markers: list[str], limit: float) -> str | None:
        """The first of ``markers`` the log shows, EXITED if the process ends first, or None after ``limit``."""
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            text = self.text()
            seen = [(text.index(marker), marker) for marker in markers if marker in text]
            if seen:
                return min(seen)[1]
            if self.process.poll() is not None:
                return EXITED
            time.sleep(0.2)
        return None

    def end_lifespan(self) -> None:
        self.process.stdin.write(b"\n")
        self.process.stdin.flush()

    def stop(self) -> None:
        self.process.stdin.close()
        self.process.wait(timeout=START_LIMIT_SECONDS)


@pytest.fixture
def start(tmp_path: Path) -> Iterator[Callable[..., _Child]]:
    children: list[_Child] = []

    def _start(
        name: str,
        root: Path | str,
        db: Path | None,
        *args: str,
        script: str = CONTROLLER_PROCESS,
        own_group: bool = False,
    ) -> _Child:
        env = {
            **os.environ,
            "PYTHONPATH": str(CONTROLLER),
            "APPROVAL_ROOT": str(root),
            "STATE_DB_PATH": str(db) if db else "",
            # No browser node to reach: the start is the lifespan's, and nothing in it needs one.
            "CONNECT_AT_STARTUP": "false",
        }
        log = tmp_path / f"{name}.log"
        with open(log, "wb") as output:
            # A working directory with no .env in it, which Settings would read.
            process = subprocess.Popen(
                [sys.executable, "-c", script, *args],
                cwd=tmp_path,
                env=env,
                stdin=subprocess.PIPE,
                stdout=output,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if own_group and sys.platform == "win32" else 0,
            )
        child = _Child(process, log)
        children.append(child)
        return child

    yield _start
    for child in children:
        if child.process.poll() is None:
            child.process.kill()
        child.process.wait(timeout=START_LIMIT_SECONDS)
        child.process.stdin.close()


def _started(child: _Child) -> None:
    assert child.first_of([STARTED], START_LIMIT_SECONDS) == STARTED, child.text()


def _refused(child: _Child) -> None:
    outcome = child.first_of([STARTED], REFUSAL_LIMIT_SECONDS)
    assert outcome == EXITED, f"{child.log.stem}: a second process on the store started:\n{child.text()}"
    assert child.process.returncode != 0
    assert REFUSED in child.text(), child.text()


def _in_this_process(stack: ExitStack, main, root: Path, db: Path | None) -> None:
    """The lifespan run in this process on ``root`` and ``db``, the services it starts stubbed (as in
    test_api_token.py)."""
    for service in (main.manager, main.job_queue, main.cron_service, main.maintenance):
        stack.enter_context(patch.object(service, "startup", new=AsyncMock()))
        stack.enter_context(patch.object(service, "shutdown", new=AsyncMock()))
    stack.enter_context(patch.object(main.manager, "list_sessions", new=AsyncMock(return_value=[])))
    stack.enter_context(patch.object(main.settings, "approval_root", str(root)))
    stack.enter_context(patch.object(main.settings, "state_db_path", str(db) if db else None))


async def _start_and_stop(main) -> None:
    async with main.lifespan(main.app):
        pass


def _in_both_stores(root: Path, db: Path, approval_id: str) -> tuple[str, str]:
    """An approval's status in the file store and in SQLite."""
    in_the_file = json.loads((root / f"{approval_id}.json").read_text(encoding="utf-8"))["status"]
    with closing(sqlite3.connect(db)) as database:
        (in_sqlite,) = database.execute("SELECT status FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    return in_the_file, in_sqlite


def _taken(path: Path) -> bool:
    """Whether a fresh handle on ``path`` cannot take its lock."""
    from app.witness_anchor import release_lock, try_exclusive_lock

    with open(path, "r+b") as other:
        if try_exclusive_lock(other):
            release_lock(other)
            return False
        return True


def test_a_second_process_on_the_same_root_or_the_same_database_does_not_start_and_says_why(start, tmp_path):
    root, db = tmp_path / "approvals", tmp_path / "db" / "state.db"
    _started(start("first", root, db))

    # The same store spelled otherwise: the root relative to the working directory, the database through "..".
    same_root = start("same-root", "approvals", None)
    same_db = start("same-db", tmp_path / "other-approvals", tmp_path / "db" / ".." / "db" / "state.db")
    for second, store in ((same_root, root), (same_db, db)):
        _refused(second)
        refusal = next((line for line in second.text().splitlines() if REFUSED in line), "")
        # The refusal names the store's path and the step: one worker, one process per store.
        for named in (str(store), "--workers 1"):
            assert named in refusal, f"{second.log.stem}: the refusal does not name {named!r}:\n{second.text()}"


@pytest.mark.parametrize("ending", ["stopped", "killed"])
def test_the_next_process_starts_once_the_first_has_ended(start, tmp_path, ending):
    root, db = tmp_path / "approvals", tmp_path / "db" / "state.db"
    first = start("first", root, db)
    _started(first)
    if ending == "stopped":
        first.stop()
    else:
        first.process.kill()
        first.process.wait(timeout=START_LIMIT_SECONDS)

    _started(start("next", root, db))


def test_a_process_whose_lifespan_has_ended_keeps_the_store_while_it_runs(start, tmp_path):
    root, db = tmp_path / "approvals", tmp_path / "db" / "state.db"
    first = start("first", root, db)
    _started(first)
    first.end_lifespan()
    assert first.first_of([SHUT_DOWN], START_LIMIT_SECONDS) == SHUT_DOWN, first.text()

    _refused(start("second", root, db))
    assert first.process.poll() is None, first.text()
    first.stop()
    _started(start("next", root, db))


def test_an_arguments_write_is_in_the_store_when_another_process_gets_it(start, tmp_path):
    from app.approval_store_lock import lock_paths

    root = tmp_path / "approvals"
    ((path, _setting),) = lock_paths(str(root), None)
    writer = start("writer", root, None, str(WRITE_HELD_SECONDS), script=WRITER_PROCESS)
    assert writer.first_of([LIFESPAN_ENDED], START_LIMIT_SECONDS) == LIFESPAN_ENDED, writer.text()

    # This process waits for the store to come free, as another controller would, then looks at what the writer wrote.
    deadline = time.monotonic() + START_LIMIT_SECONDS
    while _taken(path):
        assert time.monotonic() < deadline, writer.text()
        time.sleep(0.05)
    written = [arguments.read_text(encoding="utf-8") for arguments in root.glob("*.arguments")]
    assert written == ["{}"], f"the store came free before the writer's write was in it:\n{writer.text()}"


def test_a_cancelled_approve_is_in_both_stores_after_the_lifespan_ends(start, tmp_path):
    root, db = tmp_path / "approvals", tmp_path / "db" / "state.db"
    writer = start("writer", root, db, str(WRITE_HELD_SECONDS), script=RECORD_WRITER_PROCESS)
    writer.process.wait(timeout=START_LIMIT_SECONDS)
    assert LIFESPAN_ENDED in writer.text(), writer.text()

    approval_id = re.search(r"approval (\w+)", writer.text()).group(1)
    assert _in_both_stores(root, db, approval_id) == ("approved", "approved"), writer.text()


def test_a_lifespan_in_a_new_event_loop_after_a_shutdown_that_waited_on_a_write_writes_both_stores(start, tmp_path):
    root, db = tmp_path / "approvals", tmp_path / "db" / "state.db"
    child = start("row", root, db, str(WRITE_HELD_SECONDS), script=ROW_PROCESS)
    child.process.wait(timeout=START_LIMIT_SECONDS)
    approvals = re.search(r"approvals (\w+) (\w+) (\w+)", child.text()).groups()

    statuses = [_in_both_stores(root, db, approval_id) for approval_id in approvals]
    assert statuses == [("approved", "approved"), ("approved", "approved"), ("rejected", "rejected")], child.text()


@pytest.mark.skipif(STOP_SIGNAL is None, reason="no signal stops a child process here")
@pytest.mark.parametrize("request_ending", ["running", CANCELLED])
def test_a_controller_stopped_by_a_signal_during_an_arguments_write_has_written_them_when_it_exits(
    start, tmp_path, request_ending
):
    root = tmp_path / "approvals"
    args = [str(WRITE_HELD_SECONDS)] + ([CANCELLED] if request_ending == CANCELLED else [])
    child = start("signalled", root, None, *args, script=SIGNALLED_PROCESS, own_group=True)
    _started(child)
    marker = CANCELLED if request_ending == CANCELLED else WRITING
    assert child.first_of([marker], START_LIMIT_SECONDS) == marker, child.text()

    child.process.send_signal(STOP_SIGNAL)
    child.process.wait(timeout=START_LIMIT_SECONDS)
    written = [arguments.read_text(encoding="utf-8") for arguments in root.glob("*.arguments")]
    assert written == ["{}"], child.text()


@pytest.mark.skipif(STOP_SIGNAL is None, reason="no signal stops a child process here")
def test_a_start_waiting_for_the_store_outwaits_a_shutdown_that_waits_on_a_slow_write(start, tmp_path):
    from app.approval_store_lock import APPROVAL_WRITES_WAIT_SECONDS

    root = tmp_path / "approvals"
    slow_write = str(SLOW_WRITE_SHARE * APPROVAL_WRITES_WAIT_SECONDS / WAITS_DIVIDED_BY)
    old = start("old", root, None, slow_write, "at-shutdown", script=SHORTER_WAITS + SIGNALLED_PROCESS, own_group=True)
    _started(old)
    new = start("new", root, None, script=SHORTER_WAITS + CONTROLLER_PROCESS)
    assert new.first_of([WAITING, STARTED], START_LIMIT_SECONDS) == WAITING, new.text()

    old.process.send_signal(STOP_SIGNAL)
    _started(new)
    assert WRITING in old.text(), old.text()


def test_a_restart_that_overlaps_the_old_process_starts_once_the_old_one_has_stopped(start, tmp_path):
    root, db = tmp_path / "approvals", tmp_path / "db" / "state.db"
    old = start("old", root, db)
    _started(old)

    new = start("new", root, db)
    # The new process reached the store while the old one held it, and waits for it.
    assert new.first_of([WAITING, STARTED], START_LIMIT_SECONDS) == WAITING, new.text()
    old.stop()
    _started(new)


def test_a_start_refused_while_taking_the_locks_lets_go_of_those_it_took_and_keeps_those_held_before(start, tmp_path):
    """Failed startup releases a newly acquired root lock and preserves a previously held root lock."""
    from app import approval_store_lock, main
    from app.approval_store_lock import ApprovalStoreInUse, lock_paths

    root, db = tmp_path / "approvals", tmp_path / "db" / "state.db"
    ((root_lock, _setting),) = lock_paths(str(root), None)
    _started(start("holder", tmp_path / "holder-approvals", db))

    with ExitStack() as stack:
        _in_this_process(stack, main, root, db)
        stack.enter_context(patch.object(approval_store_lock, "APPROVAL_LOCK_WAIT_SECONDS", SHORT_WAIT_SECONDS))
        credentials = stack.enter_context(patch.object(main, "ensure_api_credential"))
        with pytest.raises(ApprovalStoreInUse) as refused:
            asyncio.run(_start_and_stop(main))
        assert "STATE_DB_PATH" in str(refused.value)
        credentials.assert_not_called()
        main.manager.startup.assert_not_awaited()
        assert not _taken(root_lock), "the refused start kept the root's lock it took"

        with patch.object(main.settings, "state_db_path", None):
            asyncio.run(_start_and_stop(main))
        main.manager.startup.assert_awaited_once()
        with pytest.raises(ApprovalStoreInUse):
            asyncio.run(_start_and_stop(main))
        assert _taken(root_lock), "the refused start let go of the root's lock this process held before it"


@pytest.mark.parametrize("spelling", ["through-dot-dot", pytest.param("extended-prefix", marks=WINDOWS_ONLY)])
def test_two_lifespans_in_a_row_in_one_process_on_one_store_both_start_and_the_store_stays_held_between(
    tmp_path, caplog, spelling
):
    from app import approval_store_lock, main
    from app.approval_store_lock import lock_paths

    root = tmp_path / "approvals"
    ((path, _setting),) = lock_paths(str(root), None)
    with ExitStack() as stack:
        _in_this_process(stack, main, root, None)
        stack.enter_context(patch.object(approval_store_lock, "APPROVAL_LOCK_WAIT_SECONDS", SHORT_WAIT_SECONDS))
        asyncio.run(_start_and_stop(main))
        assert _taken(path), "this process let go of the store between its two lifespans"

        # The same store written another way: the next lifespan uses the lock this process holds, and does not wait.
        other = tmp_path / "x" / ".." / "approvals" if spelling == "through-dot-dot" else EXTENDED_PREFIX + str(root)
        stack.enter_context(patch.object(main.settings, "approval_root", str(other)))
        with caplog.at_level(logging.WARNING, logger="app.approval_store_lock"):
            asyncio.run(_start_and_stop(main))
        assert WAITING not in caplog.text, caplog.text
        assert main.manager.startup.await_count == 2


def test_a_second_lifespan_at_the_same_time_in_one_process_on_one_store_is_refused(tmp_path):
    from app import approval_store_lock, main
    from app.approval_store_lock import ApprovalStoreInUse

    async def two_at_once() -> None:
        async with main.lifespan(main.app):
            with pytest.raises(ApprovalStoreInUse):
                async with main.lifespan(main.app):
                    pass

    with ExitStack() as stack:
        _in_this_process(stack, main, tmp_path / "approvals", None)
        stack.enter_context(patch.object(approval_store_lock, "APPROVAL_LOCK_WAIT_SECONDS", SHORT_WAIT_SECONDS))
        asyncio.run(two_at_once())
        main.manager.startup.assert_awaited_once()


def test_lifespan_refuses_an_approval_root_inside_the_artifact_root(tmp_path):
    from app import main

    artifacts = tmp_path / "artifacts"
    with ExitStack() as stack:
        _in_this_process(stack, main, artifacts / "approvals", None)
        stack.enter_context(patch.object(main.settings, "artifact_root", str(artifacts)))
        with pytest.raises(RuntimeError, match=r"APPROVAL_ROOT .* ARTIFACT_ROOT"):
            asyncio.run(_start_and_stop(main))
        main.manager.startup.assert_not_awaited()
        main.maintenance.startup.assert_not_awaited()


def test_the_lock_files_stay_so_a_start_that_opened_them_before_their_holder_ended_contends_with_the_next(
    start, tmp_path
):
    """The lock files stay where they are: a start that opened them, and had not locked them, when their holder
    ended contends with the next holder on the same two files."""
    from app.approval_store_lock import lock_paths
    from app.witness_anchor import try_exclusive_lock

    root, db = tmp_path / "approvals", tmp_path / "db" / "state.db"
    holder = start("holder", root, db)
    _started(holder)
    with ExitStack() as opened:
        handles = [opened.enter_context(open(path, "r+b")) for path, _setting in lock_paths(str(root), str(db))]
        holder.stop()
        _started(start("next", root, db))
        for handle in handles:
            assert not try_exclusive_lock(handle), f"two holders of {handle.name}"


def test_the_lifespan_takes_the_stores_locks_before_its_temp_directory_step(tmp_path):
    from app import main, process_hardening
    from app.approval_store_lock import lock_paths

    root = tmp_path / "approvals"
    ((path, _setting),) = lock_paths(str(root), None)
    held = []
    with ExitStack() as stack:
        _in_this_process(stack, main, root, None)
        stack.enter_context(
            patch.object(
                process_hardening,
                "use_private_temp_directory",
                side_effect=lambda: held.append(path.is_file() and _taken(path)),
            )
        )
        asyncio.run(_start_and_stop(main))
    assert held == [True], "the temp directory step ran before the store's locks were taken"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the controller's own temp directory is Linux's")
def test_a_second_process_refused_on_the_store_leaves_the_running_ones_temp_files_in_place(start, tmp_path):
    from app.process_hardening import PRIVATE_TEMP_NAME

    root, data = tmp_path / "approvals", tmp_path / "data"
    data.mkdir()
    running = start("running", root, None, str(data))
    _started(running)
    temp = data / PRIVATE_TEMP_NAME
    assert temp.is_dir(), running.text()
    in_use = temp / "a-running-controllers-temp-file"
    in_use.write_text("in use", encoding="utf-8")

    _refused(start("second", root, None, str(data)))
    assert in_use.read_text(encoding="utf-8") == "in use"


def test_the_lifespan_names_the_setting_and_the_directory_of_a_lock_file_it_cannot_make(tmp_path):
    from app import main

    not_a_directory = tmp_path / "a-file"
    not_a_directory.write_text("", encoding="utf-8")
    with ExitStack() as stack:
        _in_this_process(stack, main, tmp_path / "approvals", not_a_directory / "state.db")
        with pytest.raises(RuntimeError) as refused:
            asyncio.run(_start_and_stop(main))
    message = str(refused.value)
    for named in ("STATE_DB_PATH", str(not_a_directory.resolve()), "can write in"):
        assert named in message, message


@pytest.mark.parametrize(
    "stat_error",
    [
        NotADirectoryError(errno.ENOTDIR, "Not a directory"),
        PermissionError(errno.EACCES, "Permission denied"),
    ],
)
def test_a_stat_not_a_directory_or_permission_error_names_the_setting_without_opening(tmp_path, stat_error):
    from app import approval_store_lock, main
    from app.approval_store_lock import lock_paths

    root = tmp_path / "approvals"
    db_path = tmp_path / "blocked" / "state.db"
    ((_, _), (db_lock, _)) = lock_paths(str(root), str(db_path))
    real_stat = os.stat

    def failing_stat(target, *args, **kwargs):
        if isinstance(target, (str, os.PathLike)) and Path(target) == db_lock:
            raise stat_error
        return real_stat(target, *args, **kwargs)

    with ExitStack() as stack:
        _in_this_process(stack, main, root, db_path)
        opened = stack.enter_context(patch.object(approval_store_lock, "_opened", wraps=approval_store_lock._opened))
        stack.enter_context(patch.object(os, "stat", failing_stat))
        with pytest.raises(RuntimeError) as refused:
            asyncio.run(_start_and_stop(main))
    message = str(refused.value)
    for named in ("STATE_DB_PATH", str(db_lock.parent), "can write in"):
        assert named in message, message
    assert not any(call.args[0] == db_lock for call in opened.call_args_list), opened.call_args_list


def test_a_start_whose_stat_of_a_lock_file_this_process_holds_fails_opens_no_second_handle_on_it(tmp_path):
    from app import approval_store_lock, main
    from app.approval_store_lock import lock_paths

    root = tmp_path / "approvals"
    ((path, _setting),) = lock_paths(str(root), None)
    stat = os.stat

    def stale(target, *args, **kwargs):
        if isinstance(target, (str, os.PathLike)) and Path(target) == path:
            raise OSError(errno.ESTALE, "Stale file handle", str(target))
        return stat(target, *args, **kwargs)

    with ExitStack() as stack:
        _in_this_process(stack, main, root, None)
        asyncio.run(_start_and_stop(main))
        opened = stack.enter_context(patch.object(approval_store_lock, "_opened", wraps=approval_store_lock._opened))
        stack.enter_context(patch.object(os, "stat", stale))
        with pytest.raises(OSError) as failed:
            asyncio.run(_start_and_stop(main))
    assert failed.value.errno == errno.ESTALE, failed.value
    opened.assert_not_called()


def test_a_shutdown_step_error_does_not_stop_the_steps_after_it(tmp_path):
    from app import main
    from app.approval_store_lock import lock_paths

    root = tmp_path / "approvals"
    ((path, _setting),) = lock_paths(str(root), None)
    with ExitStack() as stack:
        _in_this_process(stack, main, root, None)
        main.maintenance.shutdown.side_effect = RuntimeError("the maintenance shutdown failed")
        with pytest.raises(RuntimeError, match="the maintenance shutdown failed"):
            asyncio.run(_start_and_stop(main))
        for service in (main.cron_service, main.job_queue, main.manager):
            service.shutdown.assert_awaited_once()
    assert _taken(path), "this process let go of the store"


class _PublicLock:
    """An asyncio.Lock used through ``async with`` alone: nothing of its private state."""

    def __init__(self) -> None:
        self._inner = asyncio.Lock()

    async def __aenter__(self) -> None:
        await self._inner.acquire()

    async def __aexit__(self, *exc_info: object) -> None:
        self._inner.release()


def test_approval_store_enters_its_lock_in_the_counted_context():
    tree = ast.parse((CONTROLLER / "app" / "approvals.py").read_text(encoding="utf-8"))
    store = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "ApprovalStore")
    locked = next(node for node in store.body if isinstance(node, ast.AsyncFunctionDef) and node.name == "_locked")
    entries = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.AsyncWith)
        for item in node.items
        if isinstance(context := item.context_expr, ast.Attribute)
        and context.attr == "_lock"
        and isinstance(context.value, ast.Name)
        and context.value.id == "self"
    ]
    assert len(entries) == 1, [node.lineno for node in entries]
    assert entries[0] in ast.walk(locked)


def test_a_write_waiting_for_the_stores_lock_when_the_shutdown_waits_runs_before_the_wait_returns(tmp_path):
    from app import approvals
    from app.approvals import ApprovalStore
    from app.models import BrowserActionDecision

    store = ApprovalStore(tmp_path / "approvals")
    store._lock = _PublicLock()
    upsert = store.file_store.upsert
    order: list[str] = []

    async def scenario() -> None:
        await store.startup()
        ids = []
        for n in range(2):
            action = BrowserActionDecision(action="click", reason="Pay", element_id=f"op-{n}", risk_category="payment")
            record = await store.create_or_reuse_pending(session_id="s1", kind="payment", reason="Pay", action=action)
            ids.append(record.id)
        go = asyncio.Event()

        async def held_upsert(record) -> None:
            if record.id == ids[0]:
                await go.wait()
            await upsert(record)
            if record.id == ids[1]:
                order.append("queued write")

        async def shutdown_wait() -> None:
            await store.wait_for_writes(SHORT_WAIT_SECONDS)
            order.append("wait returned")

        with patch.object(store.file_store, "upsert", held_upsert):
            tasks = []
            for step in (store.approve(ids[0]), store.reject(ids[1]), shutdown_wait()):
                tasks.append(asyncio.create_task(step))
                await asyncio.sleep(0)
            go.set()
            await asyncio.gather(*tasks)

    # Polling with no delay, the wait looks between the holder's release and the queued write's turn.
    with patch.object(approvals, "_WRITES_POLL_SECONDS", 0):
        asyncio.run(scenario())
    assert order == ["queued write", "wait returned"]


@pytest.mark.skipif(not DOCKERFILE.is_file(), reason="the repo's start commands are not in this tree")
def test_repo_uvicorn_start_commands_use_one_worker() -> None:
    lines = _start_lines()
    assert lines
    for name, line in lines:
        # `--workers 1` in a shell line, `"--workers", "1"` in an exec-form CMD.
        assert re.search(r'--workers"?[,\s]+"?1\b', line), f"{name} starts uvicorn without --workers 1: {line}"


@pytest.mark.parametrize(
    "value, warned",
    [("4", True), ("2", True), ("+2", True), ("1", False), ("²", False), ("two", False), (None, False)],
)
def test_runtime_policy_warns_for_multi_worker_web_concurrency(monkeypatch, value, warned) -> None:
    from app.config import Settings
    from app.runtime_policy import validate_runtime_policy

    if value is None:
        monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    else:
        monkeypatch.setenv("WEB_CONCURRENCY", value)
    warnings = validate_runtime_policy(Settings(_env_file=None)).warnings
    several = [warning for warning in warnings if "WEB_CONCURRENCY" in warning]
    assert bool(several) is warned, warnings
    for warning in several:
        assert "a second worker's start is refused: run one worker (--workers 1" in warning, warning


def _sweep_refusals(paths: dict[str, Path | str]) -> list[str]:
    """Return the cleanup-root validation errors for these settings."""
    from app.config import Settings
    from app.runtime_policy import validate_runtime_policy

    errors = validate_runtime_policy(Settings(_env_file=None, **{k: str(v) for k, v in paths.items()})).errors
    return [error for error in errors if "cleanup sweep" in error]


@pytest.mark.parametrize(
    "store_setting, cleanup_root",
    [
        ("APPROVAL_ROOT", "ARTIFACT_ROOT"),
        ("APPROVAL_ROOT", "UPLOAD_ROOT"),
        ("APPROVAL_ROOT", "AUTH_ROOT"),
        ("STATE_DB_PATH", "ARTIFACT_ROOT"),
        (None, None),
    ],
)
def test_policy_rejects_approval_storage_inside_cleanup_root(tmp_path, store_setting, cleanup_root) -> None:
    paths = {
        "ARTIFACT_ROOT": tmp_path / "artifacts",
        "UPLOAD_ROOT": tmp_path / "uploads",
        "AUTH_ROOT": tmp_path / "auth",
        "APPROVAL_ROOT": tmp_path / "approvals",
        "STATE_DB_PATH": tmp_path / "db" / "state.db",
    }
    if store_setting:
        paths[store_setting] = paths[cleanup_root] / "store" / paths[store_setting].name
    refused = _sweep_refusals(paths)
    if store_setting is None:
        assert refused == []
    else:
        assert len(refused) == 1 and store_setting in refused[0] and cleanup_root in refused[0], refused


@pytest.mark.parametrize("spelling", ["relative", "through-dot-dot"])
def test_the_runtime_policy_refuses_a_relative_or_dot_dot_path_to_a_store_inside_a_swept_root(
    tmp_path, monkeypatch, spelling
) -> None:
    monkeypatch.chdir(tmp_path)
    inside = Path("artifacts", "store", "approvals")
    root = inside if spelling == "relative" else tmp_path / "elsewhere" / ".." / inside
    refused = _sweep_refusals({"ARTIFACT_ROOT": tmp_path / "artifacts", "APPROVAL_ROOT": root})
    assert len(refused) == 1 and "APPROVAL_ROOT" in refused[0] and "ARTIFACT_ROOT" in refused[0], refused


@pytest.mark.parametrize(
    "store_setting, link_in_the_root",
    [("APPROVAL_ROOT", True), ("STATE_DB_PATH", True), ("APPROVAL_ROOT", False)],
)
def test_the_runtime_policy_refuses_a_store_a_link_puts_inside_or_reaches_from_inside_a_swept_root(
    tmp_path, store_setting, link_in_the_root
) -> None:
    artifacts, outside = tmp_path / "artifacts", tmp_path / "outside"
    store = (outside if link_in_the_root else artifacts) / "store"
    store.mkdir(parents=True)
    link = (artifacts if link_in_the_root else outside) / "link"
    link.parent.mkdir(exist_ok=True)
    target = store
    if store_setting == "STATE_DB_PATH":
        target = store / "state.db"
        target.write_bytes(b"")
    try:
        os.symlink(target, link, target_is_directory=target.is_dir())
    except OSError as exc:
        pytest.skip(f"no link can be made here: {exc}")
    refused = _sweep_refusals({"ARTIFACT_ROOT": artifacts, store_setting: link})
    assert len(refused) == 1 and store_setting in refused[0] and "ARTIFACT_ROOT" in refused[0], refused


def _directory_link(target: Path, link: Path) -> None:
    """A link at ``link`` to the directory ``target``: a junction on Windows, a symbolic link elsewhere."""
    target.mkdir(parents=True, exist_ok=True)
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        if sys.platform == "win32":
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
        else:
            os.symlink(target, link, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"no link can be made here: {exc}")


@pytest.mark.parametrize("store_setting", ["APPROVAL_ROOT", "STATE_DB_PATH"])
def test_the_runtime_policy_refuses_a_store_under_a_linked_root_through_a_link_leading_out(
    tmp_path, store_setting
) -> None:
    root = tmp_path / "artifacts-link"
    _directory_link(tmp_path / "artifacts", root)
    _directory_link(tmp_path / "outside" / "store", tmp_path / "artifacts" / "store-link")
    store = root / "store-link"
    refused = _sweep_refusals(
        {"ARTIFACT_ROOT": root, store_setting: store if store_setting == "APPROVAL_ROOT" else store / "state.db"}
    )
    assert len(refused) == 1 and store_setting in refused[0] and "ARTIFACT_ROOT" in refused[0], refused


@WINDOWS_ONLY
@pytest.mark.parametrize("prefixed", ["ARTIFACT_ROOT", "APPROVAL_ROOT"])
def test_the_runtime_policy_refuses_a_store_inside_a_swept_root_written_with_the_extended_prefix(
    tmp_path, prefixed
) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    paths = {"ARTIFACT_ROOT": str(artifacts), "APPROVAL_ROOT": str(artifacts / "store")}
    paths[prefixed] = EXTENDED_PREFIX + paths[prefixed]
    refused = _sweep_refusals(paths)
    assert len(refused) == 1 and "APPROVAL_ROOT" in refused[0] and "ARTIFACT_ROOT" in refused[0], refused
