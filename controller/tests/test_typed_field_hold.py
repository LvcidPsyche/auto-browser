"""A type's hold on the field its text goes to, by selector (app.browser.services.actions._TypedField): a read in the
element ids' world (element_ids.FocusedField) within its bound, given back whatever the page or the caller does. And
its checks that focus stays in the field through the clear, asked of the element found once.

The take was one call of Playwright's Locator.evaluate_handle(timeout=). There the timeout bounds only the wait for
the element: the evaluation on it, and the disposal of the element's handle in a finally, wait for the page with no
bound, and the hold is the caller's only once all three are done. A page that did not answer held the type and its
session, and a type cancelled once the hold was made had nothing to give back. The hold is now the world's, under a
nonce the type has before it asks: each call is a read within FIELD_RECHECK_TIMEOUT_MS that keeps the page's session,
and the release finds the hold by its nonce. Through Playwright's own Locator, over fakes of what it finds, and over a
fake of the page's CDP session.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from playwright._impl.locator import Locator
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from app.action_errors import BrowserActionError
from app.browser.element_ids import FocusedField
from app.browser.element_scripts import (
    ELEMENT_FIELD_HOLD_SCRIPT,
    ELEMENT_FOCUS_PLACE_SCRIPT,
    FOCUSED_FIELD_HOLD_SCRIPT,
    FOCUSED_FIELD_RELEASE_SCRIPT,
)
from app.browser.element_target import ElementTarget
from app.browser.element_world import PageWorld
from app.browser.services import actions
from app.browser.services.actions import _arrives_by, _TypedField

BOUND_MS = 200
# How long a step bounded at BOUND_MS may hold its caller, overhead and all: three bounds, short of the 1,000 ms a
# bound five times as long takes, which passed for it under a limit of two seconds.
WITHIN_THE_BOUND_S = 3 * BOUND_MS / 1000
# A hold's read of a plain text input: its attributes and its kind (element_scripts._FIELD_READ_JS).
PLAIN = {
    "attributes": {
        "type": "text",
        "name": "note",
        "id": "note",
        "placeholder": "",
        "aria-label": "",
        "autocomplete": "",
    },
    "kind": {"tag": "INPUT", "input_type": "text", "editing_host": False, "read_write": True},
}


class FoundField:
    """What Playwright's Locator finds for a type by selector that clears its field: the field's element, which its
    checks through the clear ask whether focus is in it, and what the element ids' world holds of the node keys go
    to. One step (``stalls``) does not answer until the test lets it (``answers``); ``asked`` says it was reached.
    ``takes`` says how many seconds a step takes to answer, by its name. ``focused`` is what the element answers when
    asked whether focus is in it, a test's to change. ``ended`` counts the disposals that answered, where a mock's
    await_count counts those begun."""

    def __init__(self, stalls: str | None = None, *, takes: dict[str, float] | None = None) -> None:
        self.stalls = stalls
        self.takes = takes or {}
        self.asked = asyncio.Event()
        self.answers = asyncio.Event()
        # The steps that stalled and were then given up on (cancelled).
        self.cut: list[str] = []
        self.focused = True
        self.ended = {"element": 0}
        self.element = SimpleNamespace(
            evaluate=AsyncMock(side_effect=self._has_focus), dispose=AsyncMock(side_effect=self._give_back)
        )
        self.locator = object.__new__(Locator)
        self.locator._frame = SimpleNamespace(_timeout=lambda timeout: timeout)
        self.locator._selector = "#note"
        self.locator.element_handle = AsyncMock(side_effect=self._find)
        # The world's hold, under each nonce it is asked for: its takes and reads, and its releases.
        self.reads: list[tuple[str, dict[str, Any]]] = []
        self.releases: list[tuple[str, dict[str, Any]]] = []
        self.world = SimpleNamespace(
            hold_field=AsyncMock(side_effect=self._held), release_field=AsyncMock(side_effect=self._released)
        )

    async def _step(self, name: str) -> None:
        await asyncio.sleep(self.takes.get(name, 0.0))
        if name == self.stalls:
            self.asked.set()
            try:
                await self.answers.wait()
            except asyncio.CancelledError:
                self.cut.append(name)
                raise

    async def _find(self, **_given: Any) -> Any:
        await self._step("finding-the-element")
        return self.element

    async def _has_focus(self, script: str) -> str:
        assert script == ELEMENT_FOCUS_PLACE_SCRIPT, script
        await self._step("asking-for-focus")
        return "in" if self.focused else "out"

    async def _give_back(self) -> None:
        await self._step("giving-the-element-back")
        self.ended["element"] += 1

    async def _held(self, nonce: str, **bounds: Any) -> dict[str, Any]:
        self.reads.append((nonce, bounds))
        await self._step("taking-the-hold" if len(self.reads) == 1 else "reading-the-hold")
        return PLAIN

    async def _released(self, nonce: str, **bounds: Any) -> dict[str, Any]:
        self.releases.append((nonce, bounds))
        await self._step("releasing-the-hold")
        return PLAIN

    def typed(self) -> _TypedField:
        return _TypedField(None, self.locator, focused=self.world)


async def _until(reached: Callable[[], bool]) -> None:
    """Wait for what nothing awaits: a give-back made in the background."""
    for _ in range(500):
        if reached():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("not reached within 5 s")


@pytest.fixture(autouse=True)
def _a_short_bound() -> Any:
    with patch.object(actions, "FIELD_RECHECK_TIMEOUT_MS", BOUND_MS):
        yield


async def test_a_hold_taken_in_time_is_read_and_given_back_once() -> None:
    # The control: the hold taken in the world under a nonce and read, then read once more as it is released, each a
    # read within the bound. A type that does not clear finds no element for checks it does not make.
    field = FoundField()
    typed = field.typed()

    await typed.take()
    taken = typed.withheld_by
    await typed.release()

    assert (taken, typed.withheld_by) == (None, None)
    bounded = {"within_ms": BOUND_MS}
    assert field.reads == [(typed._nonce, bounded)] and field.releases == [(typed._nonce, bounded)]
    field.locator.element_handle.assert_not_awaited()


class WorldSession:
    """The page's CDP session as a call in the element ids' world uses it: the world it makes, and the function it runs
    there, which answers ``PLAIN`` unless the test makes it stall (``stalls``: never answer)."""

    def __init__(self) -> None:
        self.stalls = False
        self.run: list[str] = []

    async def send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if method == "Page.createIsolatedWorld":
            return {"executionContextId": 7}
        assert method == "Runtime.callFunctionOn", method
        self.run.append(params["functionDeclaration"])
        if self.stalls:
            await asyncio.Event().wait()
        return {"result": {"type": "object", "value": PLAIN}}


def _focused(cdp: WorldSession) -> tuple[FocusedField, PageWorld]:
    world = PageWorld(SimpleNamespace(action_timeout_ms=15_000))
    world._cdp, world._frame_id = cdp, "frame-1"
    return FocusedField(world, object()), world


async def test_the_world_is_asked_for_the_hold_by_selector_with_its_own_scripts() -> None:
    cdp = WorldSession()
    focused, _world = _focused(cdp)
    typed = _TypedField(None, None, focused=focused)

    await typed.take()
    await typed.release()

    assert typed.withheld_by is None
    assert cdp.run == [FOCUSED_FIELD_HOLD_SCRIPT, FOCUSED_FIELD_RELEASE_SCRIPT]


async def test_a_hold_by_selector_the_page_does_not_answer_is_given_up_at_its_bound_and_keeps_the_session() -> None:
    # Codex's read of FX9c4 (1): still pending 1,200 ms into a take bounded at 1,000. The take and the release are
    # each a read in the world, bounded at FIELD_RECHECK_TIMEOUT_MS with the page's session left as it was: the take
    # says not read at its bound, the text is typed all the same, and the release is given up at its own.
    cdp = WorldSession()
    cdp.stalls = True
    focused, world = _focused(cdp)
    typed = _TypedField(None, None, focused=focused)

    began = time.monotonic()
    await asyncio.wait_for(typed.take(), 5)
    took = time.monotonic() - began
    began = time.monotonic()
    await asyncio.wait_for(typed.release(), 5)
    released = time.monotonic() - began

    assert typed.withheld_by == "not_read"
    assert took < WITHIN_THE_BOUND_S, took
    assert released < WITHIN_THE_BOUND_S, released
    assert world._cdp is cdp
    assert cdp.run == [FOCUSED_FIELD_HOLD_SCRIPT, FOCUSED_FIELD_RELEASE_SCRIPT]


async def _cancelled_at(field: FoundField, *, clears: bool = False) -> _TypedField:
    """A type's find (where it ``clears``), take and release, as its operation runs them, cancelled where ``field``
    stalls."""
    typed = field.typed()

    async def operation() -> None:
        try:
            if clears:
                await typed.find()
            await typed.take()
        finally:
            await typed.release()

    typing = asyncio.create_task(operation())
    await asyncio.wait_for(field.asked.wait(), 5)
    typing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await typing
    return typed


async def test_a_type_cancelled_as_its_hold_is_taken_gives_the_hold_back() -> None:
    # A cancelled call does not stop the page: the hold can be made after the type gave up on it. The type has the
    # nonce before it asks, and the release asks for the hold under it.
    field = FoundField("taking-the-hold")

    typed = await _cancelled_at(field)

    assert [nonce for nonce, _bounds in field.releases] == [typed._nonce]
    assert typed.withheld_by == "not_read"


async def test_a_type_cancelled_once_its_hold_was_taken_gives_it_and_the_element_found_back() -> None:
    # Codex's read of FX9c4 (2): a cancel while the element found was given back left the hold the type had made.
    field = FoundField("giving-the-element-back")

    typed = await _cancelled_at(field, clears=True)

    assert [nonce for nonce, _bounds in field.releases] == [typed._nonce]
    field.element.dispose.assert_awaited_once()


async def test_an_element_found_that_arrives_once_its_type_was_cancelled_is_given_back() -> None:
    # The element is found all the same, and its handle arrives with nobody waiting for it.
    field = FoundField("finding-the-element")

    await _cancelled_at(field, clears=True)
    at_the_cancel = field.ended["element"]
    field.answers.set()

    assert at_the_cancel == 0
    await _until(lambda: field.ended["element"] == 1)


async def test_an_element_whose_disposal_does_not_answer_holds_no_type() -> None:
    field = FoundField("giving-the-element-back")
    typed = field.typed()

    await typed.find()
    await asyncio.wait_for(typed.take(), 5)
    began = time.monotonic()
    await asyncio.wait_for(typed.release(), 5)
    took = time.monotonic() - began

    assert took < WITHIN_THE_BOUND_S, took
    assert typed.withheld_by is None
    # Asked of the page, and given up on at the bound: the element's disposal never answered.
    assert len(field.releases) == 1 and field.ended["element"] == 0
    field.element.dispose.assert_awaited_once()


# The checks through the clear: a type by selector that clears its field first.
BEFORE_SELECT_ALL = " before select-all (nothing was cleared)"
AFTER_SELECT_ALL = " after select-all (nothing was cleared)"
THROUGH_THE_CLEAR = " through the clear"


async def test_the_checks_through_the_clear_are_of_the_element_found_once() -> None:
    # FX9c4's staged review (15): by selector nothing asked whether focus stayed in the field through the clear. The
    # element the selector names as the type focused it is found once, asked before the clear and after each of its
    # keys: found anew by the locator each time, it could be another element by then. The hold is taken from the first
    # key, in the world.
    field = FoundField()
    typed = field.typed()

    await typed.find()
    await typed.require_focus(BEFORE_SELECT_ALL)
    await typed.take()
    await typed.require_focus(AFTER_SELECT_ALL)
    await typed.require_focus(THROUGH_THE_CLEAR)
    await typed.release()

    assert field.locator.element_handle.await_count == 1
    assert [call.args for call in field.element.evaluate.await_args_list] == [(ELEMENT_FOCUS_PLACE_SCRIPT,)] * 3
    assert typed.withheld_by is None
    assert (len(field.reads), len(field.releases), field.ended["element"]) == (1, 1, 1)


async def test_the_first_check_reads_focus_and_frames_at_one_moment() -> None:
    # B1-fix1 item 2 (Codex B1-2): the first check asked the page twice, frames refused and then not, so focus outside
    # the element at the first question and back in a plain field at the second passed the check and let frames in:
    # a move into a frame inside the element then passed every check after it. One question now says whether focus
    # is in the element, in a frame inside it, or out. The page's focus moves on at each question it is asked.
    field = FoundField()
    moves = iter(["out", "in", "framed", "framed"])

    async def asked(_script: str, *refuse_frames: bool) -> Any:
        place = next(moves)
        if refuse_frames:  # the yes-or-no question, which the two asked at 13d7ae9d
            return place == "in" or (place == "framed" and not refuse_frames[0])
        return place

    field.element.evaluate = AsyncMock(side_effect=asked)
    typed = field.typed()
    await typed.find()

    with pytest.raises(BrowserActionError) as refused:
        await typed.require_focus(BEFORE_SELECT_ALL)

    assert refused.value.code == "focus_lost"
    assert field.element.evaluate.await_count == 1


@pytest.mark.parametrize("during", [AFTER_SELECT_ALL, THROUGH_THE_CLEAR])
async def test_a_field_that_lost_focus_through_the_clear_refuses_the_type(during: str) -> None:
    field = FoundField()
    typed = field.typed()
    await typed.find()
    field.focused = False

    with pytest.raises(BrowserActionError) as refused:
        await typed.require_focus(during)
    await typed.release()

    assert refused.value.message == f"Keyboard focus would not stay in the target field{during}, so nothing was typed."
    assert (refused.value.code, refused.value.action, refused.value.retryable) == ("focus_lost", "type", True)
    # No hold was taken, and the element found is given back.
    assert (field.reads, field.releases, field.ended["element"]) == ([], [], 1)


@pytest.mark.parametrize("stalls", ["finding-the-element", "asking-for-focus"])
async def test_a_check_through_the_clear_that_cannot_be_made_refuses_the_type_at_the_bound(stalls: str) -> None:
    # An element that is not found again, or does not answer, has not said that focus is in it: the type is refused
    # as for one that said no, within the bound, and an element that arrives late is given back as it arrives.
    field = FoundField(stalls)
    typed = field.typed()

    began = time.monotonic()
    await asyncio.wait_for(typed.find(), 5)
    with pytest.raises(BrowserActionError) as refused:
        await asyncio.wait_for(typed.require_focus(AFTER_SELECT_ALL), 5)
    took = time.monotonic() - began
    await typed.release()
    field.answers.set()

    assert refused.value.code == "focus_lost"
    assert took < WITHIN_THE_BOUND_S, took
    await _until(lambda: field.ended["element"] == 1)


# A step given up on at its bound is nobody's to hear of once it fails or arrives, and a cancel the caller took is
# the caller's, whenever the step answered.


async def test_a_step_that_fails_just_after_its_bound_is_reported_to_the_loop_by_nobody() -> None:
    # An element_handle(timeout=) whose selector matches nothing answers with its own timeout a moment after the bound
    # of the same length: the type has gone on by then. Python 3.14's asyncio.shield hands such a failure to the
    # loop's exception handler, and asyncio's default one logs it at ERROR with a traceback that names the selector
    # (red there before the step was waited for by asyncio.wait; on 3.12 and 3.11 nothing is reported either way).
    field = FoundField()
    given_up_on = asyncio.Event()
    failed = asyncio.Event()

    async def fails_late(*_given: Any, **_by_name: Any) -> Any:
        # Playwright's own timeout comes a moment after the bound. Here it comes when the test says the find is
        # back, and by no clock: a sleep just past the bound fails the step before the find has given it up where
        # the loop stalls that long (a slow runner), and the test then fails over code that is right.
        await given_up_on.wait()
        failed.set()
        raise PlaywrightTimeoutError(f"Timeout {BOUND_MS}ms exceeded.")

    field.locator.element_handle = AsyncMock(side_effect=fails_late)
    typed = field.typed()
    loop = asyncio.get_running_loop()
    reported: list[str] = []
    previous = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, context: reported.append(context["message"]))
    try:
        await asyncio.wait_for(typed.find(), 5)
        found = typed._found
        given_up_on.set()  # the find is back, given up at its bound: now the step fails
        await asyncio.wait_for(failed.wait(), 5)
        for _ in range(20):
            await asyncio.sleep(0)
    finally:
        loop.set_exception_handler(previous)
        await typed.release()

    assert found is None
    assert reported == []


async def test_a_cancel_the_caller_took_is_never_answered_with_the_handle() -> None:
    # Cancelled k loop iterations after the step answered, for each k until the caller has its answer. Python 3.11's
    # asyncio.wait_for answered a caller cancelled in the iterations just after the step had answered with that answer
    # (red there for k of 1 to 3): the cancel was swallowed, and the caller went on with the handle. A cancel that
    # Task.cancel accepted must end the caller as cancelled, and the handle is given back instead.
    loop = asyncio.get_running_loop()
    for k in range(8):
        gate: asyncio.Future[None] = loop.create_future()
        given_back: list[object] = []
        handle = object()

        async def step() -> object:
            await gate
            return handle

        async def give_back(arrived: object) -> None:
            given_back.append(arrived)

        caller = asyncio.ensure_future(_arrives_by(step(), loop.time() + 5, give_back))
        for _ in range(3):
            await asyncio.sleep(0)
        gate.set_result(None)
        for _ in range(k):
            await asyncio.sleep(0)

        took = caller.cancel()
        if took:
            with pytest.raises(asyncio.CancelledError):
                await caller
            await _until(lambda: given_back == [handle])
        else:
            # The cancel came after the caller had its answer: the handle is its own, and nothing is given back.
            assert await caller is handle
        await asyncio.sleep(0.01)
        assert given_back == ([handle] if took else []), k


async def test_a_step_that_has_not_answered_by_its_bound_is_a_timeout_and_is_given_back_when_it_arrives() -> None:
    # The bound's own error, which every caller of _arrives_by reads as a step that did not arrive; the step goes on,
    # and what it answers once it was given up on is handed to the give-back.
    loop = asyncio.get_running_loop()
    gate: asyncio.Future[None] = loop.create_future()
    given_back: list[object] = []
    handle = object()

    async def step() -> object:
        await gate
        return handle

    async def give_back(arrived: object) -> None:
        given_back.append(arrived)

    with pytest.raises(TimeoutError):
        await _arrives_by(step(), loop.time() + BOUND_MS / 1000, give_back)
    assert given_back == []
    gate.set_result(None)

    await _until(lambda: given_back == [handle])
    for _ in range(20):
        await asyncio.sleep(0)
    assert given_back == [handle]  # once, and not again a turn later


@pytest.mark.parametrize("yields", [0, 1], ids=["answers-at-once", "yields-once"])
async def test_a_step_asked_once_its_bound_had_passed_is_a_timeout_and_is_given_back(yields: int) -> None:
    # A take's steps share one end, so a step that used the whole budget leaves the next one none. Waited for with
    # no time left, a step that answers within a loop turn or two was still found done, and the take went on past
    # its bound with that handle. No time left is the bound's error, and the handle is given back as it arrives.
    loop = asyncio.get_running_loop()
    given_back: list[object] = []
    handle = object()

    async def step() -> object:
        for _ in range(yields):
            await asyncio.sleep(0)
        return handle

    async def give_back(arrived: object) -> None:
        given_back.append(arrived)

    with pytest.raises(TimeoutError):
        await _arrives_by(step(), loop.time() - 1.0, give_back)

    await _until(lambda: given_back == [handle])
    for _ in range(20):
        await asyncio.sleep(0)
    assert given_back == [handle]


async def test_a_step_that_answered_by_its_bound_is_accepted_though_its_caller_hears_of_it_late() -> None:
    # The bound is on the step's answer, not on the moment its caller runs again: a loop that is busy past the bound
    # once the step has answered (here it sleeps, as a slow callback of anything else would make it) takes no handle
    # from a take that had it in time.
    loop = asyncio.get_running_loop()
    given_back: list[object] = []
    handle = object()

    async def step() -> object:
        loop.call_soon(time.sleep, 2 * BOUND_MS / 1000)  # runs once the step has answered, before its caller does
        return handle

    async def give_back(arrived: object) -> None:
        given_back.append(arrived)

    ends = loop.time() + BOUND_MS / 1000
    assert await _arrives_by(step(), ends, give_back) is handle
    assert loop.time() > ends
    for _ in range(20):
        await asyncio.sleep(0)
    assert given_back == []


async def test_the_read_after_the_clear_by_element_id_is_a_read_within_its_bound() -> None:
    # B1-fix2 item 9 (the Opus correctness read, F12): by element_id the read once the clear was done was a take's
    # call, bounded by the world's timeout (15 s), past which the world's session was reset: a page that stopped
    # answering after the clear held the type that long. It is a read, within FIELD_RECHECK_TIMEOUT_MS, that keeps the
    # page's session. The world here answers the take, and gives up on each later call at the bound it is given.
    bounds: list[dict[str, Any]] = []

    async def call(_page: Any, declaration: str, *_args: Any, effect: str, **given: Any) -> dict[str, Any]:
        assert ELEMENT_FIELD_HOLD_SCRIPT in declaration
        bounds.append(given)
        if len(bounds) == 1:
            return {"status": "ok", "tag": "t1", "value": PLAIN}
        await asyncio.sleep(given["timeout_ms"] / 1000)
        raise TimeoutError

    field = _TypedField(ElementTarget(SimpleNamespace(call=call, timeout_ms=15_000), object(), "op-1"), None)
    await field.take()
    assert field.withheld_by is None

    began = time.monotonic()
    reading = asyncio.ensure_future(field.read_after_the_clear())
    done, _ = await asyncio.wait({reading}, timeout=5)
    took = time.monotonic() - began
    reading.cancel()

    assert bounds[1] == {"timeout_ms": BOUND_MS, "setup_timeout_ms": BOUND_MS, "keep_session": True}, bounds
    assert done and took < WITHIN_THE_BOUND_S, took
    assert field.withheld_by == "not_read"
