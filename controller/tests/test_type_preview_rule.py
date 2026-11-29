"""The one rule for whether a type's preview is shown (app.browser.services.actions.preview_withheld_by), whole, and
how a type's hold asks it (_TypedField), over fakes.

A type's text was shown back wherever the node its keys went to read as not secret by its attributes. The hold now
reads the node's kind beside its attributes, in the same read, and one predicate, an allow-list, passes only a
read-write text input (a date or time one too), a read-write textarea, and a contenteditable editing host that no read
of the page's CDP session found a closed shadow root on: everything else is withheld, and says why
(`text_redacted_reason`), the strongest reason any read gave. The closed-root read is asked only of an editing host
that nothing else withholds, once, by the hold's nonce, just before the release's read.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest

from app.browser import element_world
from app.browser.services import actions
from app.browser.services.actions import BrowserActionService, _TypedField
from tests.test_witness_evidence_mode import ELEMENT_ID, _fake_element, _typing_manager

PLAIN = {"type": "", "name": "note", "id": "", "placeholder": "", "aria-label": "", "autocomplete": ""}


def _kind(
    tag: str | None, input_type: str | None = None, *, editing_host: bool = False, read_write: bool = True
) -> dict:
    return {"tag": tag, "input_type": input_type, "editing_host": editing_host, "read_write": read_write}


def _read(kind: Any, **attributes: str) -> dict[str, Any]:
    return {"attributes": {**PLAIN, **attributes}, "kind": kind}


TEXT_INPUT = _read(_kind("INPUT", "text"))
TEXTAREA = _read(_kind("TEXTAREA"))
EDITOR = _read(_kind("DIV", editing_host=True))

# The predicate's table, whole: (answer, what the closed-root read said, the reason it is withheld by or None).
TABLE = {
    **{
        f"a read-write {kind} input": (_read(_kind("INPUT", kind)), None, None)
        for kind in (
            "text",
            "search",
            "email",
            "url",
            "tel",
            "number",
            "date",
            "time",
            "month",
            "week",
            "datetime-local",
        )
    },
    **{
        f"a {kind} input": (_read(_kind("INPUT", kind, read_write=False)), None, "not_a_text_field")
        for kind in ("checkbox", "radio", "color", "range", "file", "button", "submit", "image", "hidden", "reset")
    },
    "a checkbox that read read-write": (_read(_kind("INPUT", "checkbox")), None, "not_a_text_field"),
    "an input whose type the page's getter answered for": (_read(_kind("INPUT", "TEXT")), None, "not_a_text_field"),
    "an input with no type read": (_read(_kind("INPUT")), None, "not_a_text_field"),
    "an input whose type is no string": (_read(_kind("INPUT", ["text"])), None, "not_a_text_field"),
    "a tag that is no string": (_read(_kind({"tag": "INPUT"}, "text")), None, "not_a_text_field"),
    "a read-only text input": (_read(_kind("INPUT", "text", read_write=False)), None, "not_a_text_field"),
    "a text input in an editor": (_read(_kind("INPUT", "text", editing_host=True)), None, None),
    "a read-write textarea": (TEXTAREA, None, None),
    "a read-only textarea": (_read(_kind("TEXTAREA", read_write=False)), None, "not_a_text_field"),
    # A disabled field reads :read-write false, and takes no focus: one disabled once it has focus loses it (Chromium
    # 156, measured), so no type reads one.
    "a disabled input": (_read(_kind("INPUT", "text", read_write=False)), None, "not_a_text_field"),
    "a disabled textarea": (_read(_kind("TEXTAREA", read_write=False)), None, "not_a_text_field"),
    "an input in a disabled fieldset": (_read(_kind("INPUT", "text", read_write=False)), None, "not_a_text_field"),
    "a select": (_read(_kind("SELECT", read_write=False)), None, "not_a_text_field"),
    "an editable select": (_read(_kind("SELECT", editing_host=True)), False, "not_a_text_field"),
    "an editable button": (_read(_kind("BUTTON", editing_host=True)), False, "not_a_text_field"),
    "a link": (_read(_kind("A", read_write=False)), None, "not_a_text_field"),
    "a div with a role": (_read(_kind("DIV", read_write=False)), None, "not_a_text_field"),
    "a block inside an editor": (_read(_kind("DIV")), False, "not_a_text_field"),
    "the body": (_read(_kind("BODY", read_write=False)), None, "not_a_text_field"),
    "a form": (_read(_kind("FORM", read_write=False)), None, "not_a_text_field"),
    "an svg element": (_read(_kind(None, read_write=False)), None, "not_a_text_field"),
    "an editing host with no closed root": (EDITOR, False, None),
    "an editing host with a closed root": (EDITOR, True, "not_a_text_field"),
    "an editing host whose root was not read": (EDITOR, None, "not_read"),
    "a custom element that is an editing host": (_read(_kind("X-EDITOR", editing_host=True)), False, None),
    # The kind is no name: a tag a secret word is in reads as no secret.
    "an editing host whose tag holds a secret word": (_read(_kind("OTP-INPUT", editing_host=True)), False, None),
    "an input whose resolved type is password, its attributes plain": (
        _read(_kind("INPUT", "password")),
        None,
        "not_a_text_field",
    ),
    # A secret name decides before the kind.
    "a password field": (_read(_kind("INPUT", "password"), type="password"), None, "secret_field"),
    "a text input named pin": (_read(_kind("INPUT", "text"), name="pin"), None, "secret_field"),
    "a checkbox named otp": (_read(_kind("INPUT", "checkbox", read_write=False), name="otp"), None, "secret_field"),
    "an editing host with a closed root, labelled PIN": (
        _read(_kind("DIV", editing_host=True), **{"aria-label": "PIN"}),
        True,
        "secret_field",
    ),
    # What is not a read of a node.
    "attributes and no kind": ({"attributes": PLAIN}, None, "not_a_text_field"),
    "a kind that is no mapping": ({"attributes": PLAIN, "kind": "INPUT"}, None, "not_a_text_field"),
    "attributes that are no mapping": ({"attributes": "text", "kind": _kind("INPUT", "text")}, None, "not_read"),
    "no attributes": ({"kind": _kind("INPUT", "text")}, None, "not_read"),
    "an answer of attributes alone, as before": (PLAIN, None, "not_read"),
    "no answer": (None, None, "not_read"),
    "a list": ([PLAIN], None, "not_read"),
}


@pytest.mark.parametrize("row", list(TABLE))
def test_the_preview_rule_table(row: str) -> None:
    answer, closed_root, withheld_by = TABLE[row]

    assert actions.preview_withheld_by(answer, closed_root) == withheld_by


def test_the_rule_reads_every_text_input_type_it_lists_and_no_other() -> None:
    assert actions.TEXT_INPUT_TYPES == {
        "text", "search", "email", "url", "tel", "number", "date", "time", "month", "week", "datetime-local",
    }  # fmt: skip


# ── A type's hold, by element_id and by selector ──────────────────────────


class Asked:
    """What a type's field asks, in order: each read of its hold (the take's, the read once the clear is done, the
    release's), with the bound it was asked within, and each closed-root read, with the nonce it looks by."""

    def __init__(self, reads: list[Any], *, closed: bool | None = False, cancelled_at: int | None = None) -> None:
        self.reads = list(reads)
        self.closed = closed
        # The closed-root read, counted from 1, that a cancellation ends.
        self.cancelled_at = cancelled_at
        self.log: list[tuple[str, Any]] = []

    def next_read(self, what: str, bounds: dict[str, Any]) -> Any:
        self.log.append((what, bounds))
        return self.reads.pop(0)

    async def closed_root(self, nonce: str) -> bool | None:
        self.log.append(("closed-root", nonce))
        if sum(what == "closed-root" for what, _ in self.log) == self.cancelled_at:
            raise asyncio.CancelledError
        return self.closed

    def asked(self) -> list[str]:
        return [what for what, _ in self.log]


def _holder(asked: Asked) -> SimpleNamespace:
    """What keeps a type's hold in the element ids' world, as ElementTarget and FocusedField do: a take (a read under
    the nonce it was taken with), and a release."""
    return SimpleNamespace(
        hold_field=AsyncMock(side_effect=lambda nonce, **bounds: asked.next_read("hold", bounds)),
        release_field=AsyncMock(side_effect=lambda nonce, **bounds: asked.next_read("release", bounds)),
    )


def _by_element_id(asked: Asked) -> _TypedField:
    return _TypedField(_holder(asked), None, closed_root=asked.closed_root)


def _by_selector(asked: Asked) -> _TypedField:
    return _TypedField(None, None, focused=_holder(asked), closed_root=asked.closed_root)


DRIVERS = {"element_id": _by_element_id, "selector": _by_selector}


async def _typed(field: _TypedField, *, clear_first: bool = True) -> str | None:
    """The field's reads as a type makes them: the take, the read once the clear is done, the release."""
    await field.take()
    if clear_first:
        await field.read_after_the_clear()
    await field.release()
    return field.withheld_by


@pytest.mark.parametrize("by", list(DRIVERS))
async def test_an_editing_host_is_shown_only_once_the_closed_root_read_before_the_release_says_none(by: str) -> None:
    asked = Asked([EDITOR, EDITOR, EDITOR])
    field = DRIVERS[by](asked)

    assert await _typed(field) is None
    # Once, just before the release's read, by the hold's nonce on either path: a shadow root cannot be taken off and
    # the hold keeps its node, so a read after the take or after the clear decided nothing this one does not.
    assert asked.log[2:] == [
        ("closed-root", field._nonce),
        ("release", {"within_ms": actions.FIELD_RECHECK_TIMEOUT_MS}),
    ]
    assert asked.asked() == ["hold", "hold", "closed-root", "release"]


@pytest.mark.parametrize(("closed", "withheld_by"), [(True, "not_a_text_field"), (None, "not_read")])
@pytest.mark.parametrize("by", list(DRIVERS))
async def test_an_editing_host_whose_closed_root_read_finds_a_root_or_cannot_read_keeps_no_preview(
    by: str, closed: bool | None, withheld_by: str
) -> None:
    asked = Asked([EDITOR, EDITOR, EDITOR], closed=closed)

    assert await _typed(DRIVERS[by](asked)) == withheld_by
    assert asked.asked() == ["hold", "hold", "closed-root", "release"]


@pytest.mark.parametrize("by", list(DRIVERS))
async def test_a_type_cancelled_in_the_closed_root_read_before_the_release_still_gives_its_hold_back(by: str) -> None:
    # The read before the release is a step of its own: in the release's step, a cancellation there skipped the
    # release script, and the page kept the hold's listeners and observer for good.
    asked = Asked([EDITOR, EDITOR, EDITOR], cancelled_at=1)
    field = DRIVERS[by](asked)
    await field.take()
    await field.read_after_the_clear()

    with pytest.raises(asyncio.CancelledError):
        await field.release()

    assert asked.asked() == ["hold", "hold", "closed-root", "release"]
    assert field.withheld_by == "not_read"


@pytest.mark.parametrize("read", [TEXT_INPUT, TEXTAREA], ids=["text input", "textarea"])
@pytest.mark.parametrize("by", list(DRIVERS))
async def test_the_closed_root_is_never_read_for_a_text_input_or_a_textarea(by: str, read: dict) -> None:
    asked = Asked([read, read, read], closed=True)

    assert await _typed(DRIVERS[by](asked)) is None
    assert asked.asked() == ["hold", "hold", "release"]


@pytest.mark.parametrize("by", list(DRIVERS))
async def test_each_read_after_the_take_is_bounded_as_a_read_and_by_selector_the_take_too(by: str) -> None:
    # By element_id the take is the element's step, bounded by the world's timeout; every other call is a read within
    # FIELD_RECHECK_TIMEOUT_MS.
    asked = Asked([TEXT_INPUT, TEXT_INPUT, TEXT_INPUT])

    await _typed(DRIVERS[by](asked))

    bounded = {"within_ms": actions.FIELD_RECHECK_TIMEOUT_MS}
    take = {} if by == "element_id" else bounded
    assert asked.log == [("hold", take), ("hold", bounded), ("release", bounded)]


# The reads of one type, take to release, and the reason it keeps: the strongest any read gave (secret_field, then
# not_a_text_field, then not_read).
PRECEDENCE = {
    "a field that turns secret by the release": ([TEXT_INPUT, TEXT_INPUT, _read(_kind("INPUT", "password"), type="password")], "secret_field"),
    "a checkbox that turns secret by the release": ([_read(_kind("INPUT", "checkbox", read_write=False)), _read(_kind("INPUT", "checkbox", read_write=False), name="pin")], "secret_field"),
    "a secret field that focus then left": ([_read(_kind("INPUT", "text"), name="pin"), None], "secret_field"),
    "a button that focus then left": ([_read(_kind("BUTTON", read_write=False)), None], "not_a_text_field"),
    "no node at the take, a button by the release": ([None, _read(_kind("BUTTON", read_write=False))], "not_a_text_field"),
    "a text input that focus left by the release": ([TEXT_INPUT, TEXT_INPUT, None], "not_read"),
    "a text input made a button's read by the clear": ([TEXT_INPUT, _read(_kind("BUTTON", read_write=False)), TEXT_INPUT], "not_a_text_field"),
}  # fmt: skip


@pytest.mark.parametrize("case", list(PRECEDENCE))
@pytest.mark.parametrize("by", list(DRIVERS))
async def test_a_type_keeps_the_strongest_reason_any_read_gave(by: str, case: str) -> None:
    reads, withheld_by = PRECEDENCE[case]

    assert await _typed(DRIVERS[by](Asked(reads))) == withheld_by


async def test_a_take_by_selector_that_fails_reads_not_read() -> None:
    focused = SimpleNamespace(hold_field=AsyncMock(side_effect=RuntimeError("the page went")))
    field = _TypedField(None, None, focused=focused, closed_root=Asked([]).closed_root)

    await field.take()

    assert field.withheld_by == "not_read"


async def test_a_field_with_no_closed_root_read_withholds_an_editing_host() -> None:
    # A field made with no way to read the page's closed roots cannot pass an editing host.
    asked = Asked([EDITOR, EDITOR, EDITOR])

    assert await _typed(_TypedField(_holder(asked), None)) == "not_read"


# ── What a type's target says of its withheld text ────────────────────────


def test_a_text_marked_sensitive_says_so() -> None:
    payload = BrowserActionService.text_target_payload(
        {"selector": "#t"}, "hunter2", clear_first=True, sensitive=True, preview_chars=80
    )
    BrowserActionService.withhold_text_preview(payload)
    BrowserActionService.withhold_text_preview(payload, "secret_field")
    BrowserActionService.give_back_text_preview(payload, {})

    assert payload == {
        "selector": "#t",
        "clear_first": True,
        "text_redacted": True,
        "text_redacted_reason": "sensitive",
    }


def test_a_withheld_text_says_why_and_a_preview_given_back_says_nothing_of_it() -> None:
    payload = BrowserActionService.text_target_payload(
        {"selector": "#t"}, "x" * 90, clear_first=False, sensitive=False, preview_chars=80
    )
    preview = {key: payload[key] for key in ("text_preview", "text_truncated")}

    BrowserActionService.withhold_text_preview(payload)
    before_the_operation = dict(payload)
    BrowserActionService.withhold_text_preview(payload, "not_a_text_field")
    withheld = dict(payload)
    BrowserActionService.give_back_text_preview(payload, preview)

    assert before_the_operation == {
        "selector": "#t",
        "clear_first": False,
        "text_redacted": True,
        "text_redacted_reason": "not_read",
    }
    assert withheld["text_redacted_reason"] == "not_a_text_field"
    assert payload == {"selector": "#t", "clear_first": False, "text_preview": "x" * 80, "text_truncated": True}


# ── The closed-root read over a fake CDP session ──────────────────────────


class FakeCdp:
    """The page's CDP session as the closed-root read uses it: the node the world's script finds by the hold's nonce
    (``node``: an object id or None), and the shadow roots ``describeNode`` names for it. ``fails`` names a method that
    raises, ``stalls`` one that never answers."""

    def __init__(self, *, roots: list[str] | None = None, node: str | None = "node-1") -> None:
        self.roots = roots or []
        self.node = node
        self.fails: str | None = None
        self.stalls: str | None = None
        self.sent: list[tuple[str, dict[str, Any] | None]] = []

    async def send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.sent.append((method, params))
        if method == self.stalls:
            await asyncio.Event().wait()
        if method == self.fails:
            raise element_world.PlaywrightError("Protocol error: the node is gone")
        if method == "Page.createIsolatedWorld":
            return {"executionContextId": 7}
        if method == "Runtime.callFunctionOn":
            if self.node is None:
                return {"result": {"type": "object", "subtype": "null", "value": None}}
            return {"result": {"type": "object", "subtype": "node", "objectId": self.node}}
        if method == "DOM.describeNode":
            return {"node": {"nodeName": "DIV", "shadowRoots": [{"shadowRootType": root} for root in self.roots]}}
        if method == "Runtime.releaseObjectGroup":
            return {}
        raise AssertionError(method)

    def methods(self) -> list[str]:
        return [method for method, _ in self.sent]

    def group(self) -> str:
        (call,) = [params for method, params in self.sent if method == "Runtime.callFunctionOn"]
        return call["objectGroup"]

    async def released(self) -> list[dict[str, Any] | None]:
        """The releases of an object group sent, once the one the read sends in the background is."""
        for _ in range(500):
            releases = [params for method, params in self.sent if method == "Runtime.releaseObjectGroup"]
            if releases:
                return releases
            await asyncio.sleep(0.01)
        raise AssertionError("no release sent within 5 s")


def _world(cdp: FakeCdp) -> element_world.PageWorld:
    world = element_world.PageWorld(SimpleNamespace(action_timeout_ms=15_000))
    world._cdp, world._frame_id = cdp, "frame-1"
    return world


# What the world runs to find the node: the fake session answers for it.
FINDER = "(nonce) => null"
NONCE = "nonce-1"


async def _asked(cdp: FakeCdp, within_ms: int = 200) -> bool | None:
    return await _world(cdp).closed_shadow_root(object(), FINDER, NONCE, within_ms=within_ms)


@pytest.mark.parametrize(
    ("roots", "closed"),
    [([], False), (["user-agent"], False), (["open"], False), (["closed"], True), (["open", "closed"], True)],
)
async def test_the_closed_root_read_matches_a_closed_root_only(roots: list[str], closed: bool) -> None:
    cdp = FakeCdp(roots=roots)

    assert await _asked(cdp) is closed
    # The node by reference from the finder, by the hold's nonce: no read of it to check against.
    (call,) = [params for method, params in cdp.sent if method == "Runtime.callFunctionOn"]
    assert call["functionDeclaration"] == FINDER
    assert call["returnByValue"] is False and call["executionContextId"] == 7
    assert call["arguments"] == [{"value": NONCE}]
    (described,) = [params for method, params in cdp.sent if method == "DOM.describeNode"]
    assert described == {"objectId": "node-1", "depth": 0, "pierce": True}
    assert await cdp.released() == [{"objectGroup": call["objectGroup"]}]
    assert cdp.methods() == [
        "Page.createIsolatedWorld",
        "Runtime.callFunctionOn",
        "DOM.describeNode",
        "Runtime.releaseObjectGroup",
    ]


async def test_the_closed_root_read_that_finds_no_node_answers_none() -> None:
    cdp = FakeCdp(node=None)

    assert await _asked(cdp) is None
    assert await cdp.released() == [{"objectGroup": cdp.group()}]
    assert "DOM.describeNode" not in cdp.methods()


@pytest.mark.parametrize("method", ["Page.createIsolatedWorld", "Runtime.callFunctionOn", "DOM.describeNode"])
async def test_the_closed_root_read_that_fails_answers_none(method: str) -> None:
    cdp = FakeCdp(roots=["closed"])
    cdp.fails = method

    assert await _asked(cdp) is None


@pytest.mark.parametrize("method", ["Runtime.callFunctionOn", "DOM.describeNode"])
async def test_the_closed_root_read_the_page_does_not_answer_answers_none_within_its_bound_and_keeps_the_session(
    method: str,
) -> None:
    cdp = FakeCdp(roots=["closed"])
    cdp.stalls = method
    world = _world(cdp)
    loop = asyncio.get_running_loop()

    began = loop.time()
    answer = await asyncio.wait_for(world.closed_shadow_root(object(), FINDER, NONCE, within_ms=200), 5)
    took = loop.time() - began

    assert answer is None
    assert took < 0.6, took
    assert world._cdp is cdp


@pytest.mark.parametrize("ends", ["stalls", "fails"])
@pytest.mark.parametrize("method", ["Page.createIsolatedWorld", "Runtime.callFunctionOn", "DOM.describeNode"])
async def test_the_closed_root_reads_objects_are_released_whatever_ended_the_read(method: str, ends: str) -> None:
    # The release was sent with what was left of the read's bound: a step that stalled until the bound was spent left
    # none, so the release was never sent, and the read's objects (the node, by reference) stayed in the page's
    # session for as long as it lived. It has a bound of its own now, and is sent in the background.
    cdp = FakeCdp(roots=["closed"])
    setattr(cdp, ends, method)

    assert await _asked(cdp) is None
    (release,) = await cdp.released()
    sent = cdp.methods()
    assert sent[sent.index(method) + 1 :] == ["Runtime.releaseObjectGroup"], sent
    assert release["objectGroup"].startswith(element_world.WORLD_NAME), release


async def test_a_closed_root_read_the_page_does_not_answer_ends_a_type_within_its_bound(tmp_path: Path) -> None:
    # Through the type itself, whose closed-root read is bounded by FIELD_RECHECK_TIMEOUT_MS twice: by the bound its
    # closure passes the read, and by the release's own for the step (_answered_soon). Every test above asks the read
    # directly, so with neither bound they still passed. A type by element_id into an editor, over a page session
    # whose describeNode never answers: the type ends at the bound, its text withheld as not read.
    manager = _typing_manager(tmp_path)
    manager.element_ids.element = Mock(return_value=_fake_element(AsyncMock(return_value=EDITOR)))
    manager.actions.elements.focus = AsyncMock()
    manager.actions.elements.require_focus = AsyncMock()
    cdp = FakeCdp()
    cdp.stalls = "DOM.describeNode"
    world = manager.element_ids._world(manager.sessions["s1"].page)
    world._cdp, world._frame_id = cdp, "frame-1"
    loop = asyncio.get_running_loop()

    with patch.object(actions, "FIELD_RECHECK_TIMEOUT_MS", 200), patch("asyncio.sleep", new=AsyncMock()):
        began = loop.time()
        result = await asyncio.wait_for(manager.type("s1", element_id=ELEMENT_ID, text="note"), 5)
        took = loop.time() - began

    assert took < 0.6, took
    assert "DOM.describeNode" in cdp.methods()
    assert result["target"]["text_redacted_reason"] == "not_read"
