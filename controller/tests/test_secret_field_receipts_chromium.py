"""What a type into a secret field keeps of its text, in Chromium, through the real BrowserManager, pipeline and
witness store.

A type decides whether its field is secret from the field's attributes as it runs. Attributes it could not read were
taken to say "not secret", so a password field that came in after the read had timed out kept the typed text as the
action's preview: in the result, actions.jsonl, the audit log and the receipt; and a type into a field that never
came kept the text it was to type in its failure record. The field read was the one the type named, where the text
can go to another node (an Enter that moves focus on, a label or a component around the field). The hold a type
takes on that node waits a bounded time for the page, and leaves no listener on it. And what an
approval asked for a type shows of its text, by how its field read. Only the page server is local
(test_allowed_hosts_navigation's harness).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from app.action_errors import BrowserActionError
from app.approvals import ApprovalRequiredError
from app.browser.element_scripts import (
    ELEMENT_FIELD_HOLD_SCRIPT,
    ELEMENT_FIELD_RELEASE_SCRIPT,
    ELEMENT_HAS_FOCUS_SCRIPT,
)
from app.browser.element_world import READ
from app.models import BrowserActionDecision
from tests._chromium import requires_chromium
from tests.test_allowed_hosts_navigation import (  # noqa: F401 - _shared_chromium: that module's autouse browser
    _shared_chromium,
    audit_spy,
    browser_env,
)

pytestmark = [requires_chromium, pytest.mark.asyncio(loop_scope="module")]

TEXT = "hunter2-secret"
LOGIN = '<title>login</title><input id="user" name="user"><input id="pw" type="password" aria-label="Password">'
# The password field is put in when the test says so (addPw), so its timing is the test's.
LATE = (
    "<title>login</title><script>window.addPw = (ms) => setTimeout(() => document.body.insertAdjacentHTML("
    "'beforeend', '<input id=\"pw\" type=\"password\">'), ms);</script>"
)


def _type_lines(session: Any) -> list[dict[str, Any]]:
    path = Path(session.artifact_dir) / "actions.jsonl"
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [line for line in lines if line.get("action") == "type"]


async def _type_receipt(env: Any, session_id: str) -> Any:
    receipts = [r for r in await env.manager.witness.list(session_id) if r.event_type == "browser_action"]
    (receipt,) = [r for r in receipts if r.action == "type"]
    return receipt


def _type_events(spy: Any) -> list[dict[str, Any]]:
    return [call.kwargs for call in spy.call_args_list if call.kwargs.get("event_type") == "browser_action"]


async def _late_field_env(env: Any, appears_after_ms: int | None) -> tuple[str, Any, Any]:
    """A session on LATE whose password field comes in ``appears_after_ms`` into the type's operation (never with
    None), with ACTION_TIMEOUT_MS at 1 s; the audit log spied on."""
    # The context's default timeout is set from this when the session is made.
    env.manager.settings.action_timeout_ms = 1000
    env.manager.settings.witness_enabled = True
    session_id = await env.create("/late")
    spy = audit_spy(env)
    real_ready = env.manager._ensure_witness_remote_ready

    async def field_comes_later(the_session: Any, **kwargs: Any) -> None:
        # The pipeline's last await before the operation.
        await real_ready(the_session, **kwargs)
        if appears_after_ms is not None:
            await the_session.page.evaluate("(ms) => window.addPw(ms)", appears_after_ms)

    env.manager._ensure_witness_remote_ready = field_comes_later
    return session_id, env.manager.sessions[session_id], spy


@pytest.mark.parametrize("by", ["selector", "element_id"])
async def test_a_type_into_a_password_field_not_marked_sensitive_restricts_its_receipt(tmp_path: Path, by: str) -> None:
    # The type finds the field secret as it runs and withholds its preview; the policy was asked before it ran, when
    # only the caller's mark could say so, and the receipt kept standard evidence with no sensitive_input concern.
    async with browser_env(tmp_path, {"/login": LOGIN}) as env:
        env.manager.settings.witness_enabled = True
        session_id = await env.create("/login")
        if by == "selector":
            target = {"selector": "#pw"}
        else:
            items = (await env.manager.observe(session_id, preset="text"))["interactables"]
            (field,) = [item for item in items if item.get("label") == "Password"]
            target = {"element_id": field["element_id"]}

        result = await env.manager.type(session_id, text=TEXT, **target)

        assert await env.manager.sessions[session_id].page.input_value("#pw") == TEXT
        assert result["target"].get("text_redacted") is True and "text_preview" not in result["target"]
        receipt = await _type_receipt(env, session_id)
        assert receipt.evidence_mode == "restricted"
        assert "sensitive_input" in [concern.code for concern in receipt.concerns]
        assert (receipt.evidence.before, receipt.evidence.after) == (None, None)


async def test_a_password_field_that_comes_in_late_keeps_no_preview(tmp_path: Path) -> None:
    async with browser_env(tmp_path, {"/late": LATE}) as env:
        # 0.4 s in: within the scroll's 1 s wait for it. The attributes were read first, and one that came in after
        # that read had timed out kept the preview; they are now read once the field is focused, just before the text.
        session_id, session, spy = await _late_field_env(env, 400)

        result = await env.manager.type(session_id, selector="#pw", text=TEXT)

        assert await session.page.input_value("#pw") == TEXT
        assert await session.page.get_attribute("#pw", "type") == "password"
        (line,) = _type_lines(session)
        (event,) = _type_events(spy)
        receipt = await _type_receipt(env, session_id)
        for kept in (result["target"], line["target"], event["details"]["target"], receipt.target):
            assert "text_preview" not in kept and kept.get("text_redacted") is True, kept


async def test_a_type_into_a_field_that_never_comes_records_no_preview(tmp_path: Path) -> None:
    async with browser_env(tmp_path, {"/late": LATE}) as env:
        session_id, session, spy = await _late_field_env(env, None)

        with pytest.raises(BrowserActionError):
            await env.manager.type(session_id, selector="#pw", text=TEXT)

        (line,) = _type_lines(session)
        (event,) = _type_events(spy)
        receipt = await _type_receipt(env, session_id)
        assert line["status"] == "failed"
        for kept in (line["target"], event["details"]["target"], receipt.target):
            assert "text_preview" not in kept and kept.get("text_redacted") is True, kept


# A login field that a page makes a password field once it is focused (an honest pattern), or once text is typed into
# it; and, the control, one that stays a plain field.
TURNS_SECRET = {
    "on-focus": '<title>login</title><input id="login" aria-label="Login" onfocus="this.type = `password`">',
    "as-it-is-typed-into": '<title>login</title><input id="login" aria-label="Login" oninput="this.type = `password`">',
    "never": '<title>login</title><input id="login" aria-label="Login">',
}


@pytest.mark.parametrize("when", list(TURNS_SECRET))
@pytest.mark.parametrize("by", ["selector", "element_id"])
async def test_a_field_that_turns_secret_after_it_was_first_read_keeps_no_preview(
    tmp_path: Path, by: str, when: str
) -> None:
    # The preview came back at the first read of the field's attributes, before the scroll, the focus click and the
    # clear, so the text typed into a field the page had made a password field kept its preview. The field is read
    # just before the first keystroke and again once the text is in.
    async with browser_env(tmp_path, {"/login": TURNS_SECRET[when]}) as env:
        env.manager.settings.witness_enabled = True
        session_id = await env.create("/login")
        session = env.manager.sessions[session_id]
        spy = audit_spy(env)
        if by == "selector":
            target = {"selector": "#login"}
        else:
            items = (await env.manager.observe(session_id, preset="text"))["interactables"]
            (field,) = [item for item in items if item.get("label") == "Login"]
            target = {"element_id": field["element_id"]}

        result = await env.manager.type(session_id, text=TEXT, **target)

        assert await session.page.input_value("#login") == TEXT
        secret = await session.page.get_attribute("#login", "type") == "password"
        assert secret is (when != "never")
        (line,) = _type_lines(session)
        (event,) = _type_events(spy)
        receipt = await _type_receipt(env, session_id)
        for kept in (result["target"], line["target"], event["details"]["target"], receipt.target):
            if secret:
                assert "text_preview" not in kept and kept.get("text_redacted") is True, kept
            else:
                assert kept.get("text_preview") == TEXT and "text_redacted" not in kept, kept
        assert receipt.evidence_mode == ("restricted" if secret else "standard")


async def test_a_type_by_element_id_whose_field_left_the_page_records_no_preview(tmp_path: Path) -> None:
    # By element_id the field's attributes are read first, and a read that failed (the element gone) raised before
    # the preview was withheld: the failure record kept the text it was to type, under a standard receipt.
    async with browser_env(tmp_path, {"/login": LOGIN}) as env:
        env.manager.settings.witness_enabled = True
        session_id = await env.create("/login")
        session = env.manager.sessions[session_id]
        spy = audit_spy(env)
        items = (await env.manager.observe(session_id, preset="text"))["interactables"]
        (field,) = [item for item in items if item.get("label") == "Password"]
        await session.page.evaluate("() => document.getElementById('pw').remove()")

        with pytest.raises(BrowserActionError):
            await env.manager.type(session_id, element_id=field["element_id"], text=TEXT)

        (line,) = _type_lines(session)
        (event,) = _type_events(spy)
        receipt = await _type_receipt(env, session_id)
        assert line["status"] == "failed"
        for kept in (line["target"], event["details"]["target"], receipt.target):
            assert "text_preview" not in kept and kept.get("text_redacted") is True, kept
        assert receipt.evidence_mode == "restricted"


async def _typed_into(
    env: Any, path: str, by: str, label: str, selector: str, text: str, **options: Any
) -> tuple[Any, list[Any]]:
    """Type ``text`` into the field ``selector`` names, or the element_id of the one observe labels ``label``, with
    the type's other ``options`` (clear_first, sensitive); the session, and every record of the type's target (its
    answer, actions.jsonl line, audit entry and receipt) with the receipt last."""
    env.manager.settings.witness_enabled = True
    session_id = await env.create(path)
    session = env.manager.sessions[session_id]
    spy = audit_spy(env)
    if by == "selector":
        target = {"selector": selector}
    else:
        items = (await env.manager.observe(session_id, preset="text"))["interactables"]
        (field,) = [item for item in items if item.get("label") == label]
        target = {"element_id": field["element_id"]}
    result = await env.manager.type(session_id, text=text, **target, **options)
    (line,) = _type_lines(session)
    (event,) = _type_events(spy)
    receipt = await _type_receipt(env, session_id)
    return session, [result["target"], line["target"], event["details"]["target"], receipt.target, receipt]


def _assert_withheld(records: list[Any]) -> None:
    *targets, receipt = records
    for kept in targets:
        assert "text_preview" not in kept and kept.get("text_redacted") is True, kept
    assert receipt.evidence_mode == "restricted"
    assert "sensitive_input" in [concern.code for concern in receipt.concerns]


# A user field whose Enter sends focus on to the password field, which takes the rest of the text (a login in two
# steps); one whose password field's own Enter sends focus back, so the user field has focus again once the text is
# in; and one whose page stops every focus event before it reaches a node, so nothing on the user field hears that
# focus left it.
TO_PASSWORD = "document.getElementById(`pw`).focus()"
TO_USER = "document.getElementById(`user`).focus()"
NO_FOCUS_EVENTS = (
    "<script>for (const type of [`blur`, `focus`, `focusin`, `focusout`]) "
    "window.addEventListener(type, (event) => event.stopImmediatePropagation(), true);</script>"
)
MOVES_FOCUS = {
    "and-stays": (
        f'<title>login</title><input id="user" aria-label="User" onkeydown="if (event.key === `Enter`) {TO_PASSWORD}">'
        '<input id="pw" type="password">'
    ),
    "and-comes-back": (
        f'<title>login</title><input id="user" aria-label="User" onkeydown="if (event.key === `Enter`) {TO_PASSWORD}">'
        f'<input id="pw" type="password" onkeydown="if (event.key === `Enter`) {TO_USER}">'
    ),
    "and-no-event-says-so": (
        f"<title>login</title>{NO_FOCUS_EVENTS}"
        f'<input id="user" aria-label="User" onkeydown="if (event.key === `Enter`) {TO_PASSWORD}">'
        '<input id="pw" type="password">'
    ),
}


@pytest.mark.parametrize("moves", list(MOVES_FOCUS))
@pytest.mark.parametrize("by", ["selector", "element_id"])
async def test_a_text_whose_enter_moves_focus_to_a_password_field_keeps_no_preview(
    tmp_path: Path, by: str, moves: str
) -> None:
    # Both reads were of the field the type named, and the password went into another: the named field read plain
    # before and after, so the preview kept "alice" and the password, under a standard receipt. The type holds the
    # node that has focus at the first keystroke, and its preview comes back only if that node kept focus throughout.
    text = f"alice\n{TEXT}" + ("\n" if moves == "and-comes-back" else "")
    async with browser_env(tmp_path, {"/login": MOVES_FOCUS[moves]}) as env:
        session, records = await _typed_into(env, "/login", by, "User", "#user", text)

        assert await session.page.input_value("#user") == "alice"
        assert await session.page.input_value("#pw") == TEXT
        focused = await session.page.evaluate("() => document.activeElement.id")
        assert focused == ("user" if moves == "and-comes-back" else "pw")
        _assert_withheld(records)
        if by == "element_id":
            assert await _holds_kept(env, session, records[0]["element_id"]) == 0


# A field the page makes a password field as the text goes in, and replaces with a plain input of the same id once
# the whole text is in.
REPLACED = (
    '<title>login</title><input id="login" aria-label="Login" oninput="this.type = `password`; '
    f"if (this.value.length === {len(TEXT)}) {{ const plain = document.createElement(`input`); plain.id = `login`; "
    'this.replaceWith(plain); }">'
)


@pytest.mark.parametrize("by", ["selector", "element_id"])
async def test_a_field_turned_secret_then_replaced_by_a_plain_one_keeps_no_preview(tmp_path: Path, by: str) -> None:
    # By selector the read once the text was in found the selector's field anew: the plain replacement. By element_id
    # the id's element was gone by then, which already said secret.
    async with browser_env(tmp_path, {"/login": REPLACED}) as env:
        session, records = await _typed_into(env, "/login", by, "Login", "#login", TEXT)

        assert await session.page.get_attribute("#login", "type") is None
        assert await session.page.input_value("#login") == ""
        _assert_withheld(records)


# What a selector can name that takes focus for a password field and is not it: a component whose open shadow root
# holds the field, a label around it, and a frame whose document holds it. Each with how to read the field's value.
AROUND_THE_FIELD = {
    "component": (
        '<title>login</title><div id="named"></div><script>document.getElementById("named")'
        '.attachShadow({mode: "open", delegatesFocus: true}).innerHTML = "<input type=password>";</script>',
        "() => document.getElementById('named').shadowRoot.firstChild.value",
    ),
    "label": (
        '<title>login</title><label id="named">Secret <input type="password"></label>',
        "() => document.querySelector('input').value",
    ),
    "frame": (
        '<title>login</title><iframe id="named" srcdoc="<input type=password '
        "style='position: fixed; left: 0; top: 0; width: 100%; height: 100%'>\"></iframe>",
        "() => document.getElementById('named').contentDocument.querySelector('input').value",
    ),
    # Focus is in the frame as the type begins: its clear's checks take it for focus in what the type names.
    "frame-in-a-wrapper": (
        '<title>login</title><div id="named" style="display: inline-block"><iframe id="inner" srcdoc="<input '
        "type=password style='position: fixed; left: 0; top: 0; width: 100%; height: 100%'>\"></iframe></div>",
        "() => inner.contentDocument.querySelector('input').value",
    ),
}


@pytest.mark.parametrize("named", list(AROUND_THE_FIELD))
async def test_a_type_by_a_selector_that_names_what_is_around_a_password_field_keeps_no_preview(
    tmp_path: Path, named: str
) -> None:
    # The read was of what the selector names, whose own attributes say nothing, and the text went to the password
    # field. The node the type holds and reads is the innermost focused element in what it names: the field in the
    # shadow root, or in the label. In a frame that node is the frame's document's, which the type cannot hold from
    # the page: nothing read, so nothing shown.
    page, value = AROUND_THE_FIELD[named]
    async with browser_env(tmp_path, {"/login": page}) as env:
        session, records = await _typed_into(env, "/login", "selector", "", "#named", TEXT)

        assert await session.page.evaluate(value) == TEXT
        _assert_withheld(records)


# What a type's clear meets: a wrapper the type names, around a password field the type's focus click lands on and a
# plain field of its own, to which the password field's select-all sends focus; and a plain field whose select-all
# sends focus to a password field and straight back, before the clear's check after it.
MOVES_FOCUS_IN_THE_CLEAR = {
    "to-a-plain-field-in-the-wrapper": (
        '<title>login</title><div id="named" style="display: inline-block"><input id="pw" type="password"'
        ' onkeydown="if (event.ctrlKey) plain.focus()"><input id="plain" aria-label="Note"'
        ' style="position: absolute; left: -1000px"></div>',
        "() => plain.value",
    ),
    "away-and-back": (
        '<title>note</title><input id="pw" type="password"><div id="named" style="display: inline-block">'
        '<input id="plain" aria-label="Note"'
        ' onkeydown="if (event.ctrlKey) { pw.focus(); setTimeout(() => plain.focus(), 5); }"></div>',
        "() => plain.value",
    ),
}


@pytest.mark.parametrize("moves", list(MOVES_FOCUS_IN_THE_CLEAR))
async def test_a_focus_move_during_the_clear_keeps_no_preview(tmp_path: Path, moves: str) -> None:
    # The hold was taken after the clear, so a move of focus during it was heard by nothing: from the password field
    # to a plain field in the same named wrapper, where the clear's checks still found focus, the hold was of the
    # plain field and the preview kept the text meant for the password field; and a move away and back within the
    # clear's sleeps passed both checks. The hold is taken before the clear now, of the node focus is in as it begins.
    page, value = MOVES_FOCUS_IN_THE_CLEAR[moves]
    async with browser_env(tmp_path, {"/login": page}) as env:
        session, records = await _typed_into(env, "/login", "selector", "", "#named", TEXT)

        assert await session.page.evaluate(value) == TEXT
        _assert_withheld(records)


# A plain field the clear's Delete makes a password field, and the text's last key makes plain again: plain where
# the hold is taken and where it is given back, a password field while the text goes in.
SECRET_ONLY_THROUGH_THE_TEXT = (
    '<title>note</title><input id="f" aria-label="Note" onkeydown="if (event.key === \'Delete\') this.type ='
    f" 'password'; else if (event.key.length === 1 && this.value.length === {len(TEXT) - 1}) this.type = 'text';\">"
)


@pytest.mark.parametrize("by", ["selector", "element_id"])
async def test_a_field_secret_only_between_the_clear_and_the_last_key_keeps_no_preview(tmp_path: Path, by: str) -> None:
    # B1-fix1 item 1 (Codex B1-1): with the hold taken before the clear, it was read at the take and at the release
    # alone, both plain here, and the preview of a text typed into a password field was kept, where 1.18.1, reading
    # once the clear was done, withheld it. The hold is read once more as the clear is done.
    async with browser_env(tmp_path, {"/note": SECRET_ONLY_THROUGH_THE_TEXT}) as env:
        session, records = await _typed_into(env, "/note", by, "Note", "#f", TEXT)

        assert await session.page.evaluate("() => [f.value, f.type]") == [TEXT, "text"]
        _assert_withheld(records)


# A plain field the text's first key makes a password field, and its last key plain again: plain at the take, once
# the clear is done and at the release, a password field for all but one key of the text (the Opus probe's page).
SECRET_WHILE_THE_TEXT_GOES_IN = (
    '<title>note</title><input id="f" aria-label="Note" onkeydown="if (event.key.length === 1 && !event.ctrlKey'
    f" && this.value.length === 0) this.type = 'password'; else if (event.key.length === 1 && this.value.length"
    f" === {len(TEXT) - 1}) this.type = 'text';\">"
)
# A plain field whose page sets attributes the hold does not read as each key goes in (a framework's class, its
# aria-invalid and the value attribute).
RESTYLED_WHILE_THE_TEXT_GOES_IN = (
    '<title>note</title><input id="f" aria-label="Note" oninput="this.className = `n` + this.value.length;'
    " this.setAttribute(`aria-invalid`, String(this.value.length % 2 === 0)); this.setAttribute(`value`,"
    ' this.value);">'
)


@pytest.mark.parametrize("by", ["selector", "element_id"])
async def test_a_field_secret_only_while_the_text_goes_in_keeps_no_preview(tmp_path: Path, by: str) -> None:
    # B1-fix2 item 7 (the Opus correctness read, F11; pre-existing): the hold heard focus moves alone, and read the
    # field plain at each of its reads, so the preview of a text 13 of whose 14 keys went into a password field was
    # kept. A change of an attribute the hold reads, from its take on, makes every later read say secret.
    async with browser_env(tmp_path, {"/note": SECRET_WHILE_THE_TEXT_GOES_IN}) as env:
        session, records = await _typed_into(env, "/note", by, "Note", "#f", TEXT)

        assert await session.page.evaluate("() => [f.value, f.type]") == [TEXT, "text"]
        _assert_withheld(records)


@pytest.mark.parametrize("by", ["selector", "element_id"])
async def test_a_field_whose_page_sets_other_attributes_while_the_text_goes_in_shows_its_preview(
    tmp_path: Path, by: str
) -> None:
    # The control for item 7: only the attributes field_reads_secret reads are heard.
    async with browser_env(tmp_path, {"/note": RESTYLED_WHILE_THE_TEXT_GOES_IN}) as env:
        session, records = await _typed_into(env, "/note", by, "Note", "#f", TEXT)

        assert await session.page.evaluate("() => [f.value, f.getAttribute('value'), f.className]") == [
            TEXT,
            TEXT,
            f"n{len(TEXT)}",
        ]
        _assert_shown(records, TEXT)


# A wrapper the type names, around a plain field and a frame of its own, whose field the plain field's select-all
# sends focus to.
MOVES_FOCUS_INTO_A_FRAME_IN_THE_CLEAR = (
    '<title>note</title><div id="named" style="display: inline-block"><input id="plain" aria-label="Note"'
    " onkeydown=\"if (event.ctrlKey) inner.contentDocument.querySelector('input').focus()\">"
    '<iframe id="inner" srcdoc="<input>" style="position: absolute; left: -1000px"></iframe></div>'
)


async def test_a_type_by_selector_whose_clear_sends_focus_into_a_frame_inside_the_field_is_refused(
    tmp_path: Path,
) -> None:
    # By selector the clear's checks took focus in a frame inside the named element for focus in it, where by
    # element_id it is refused: the keys went to the frame's document, and the text into its field. A frame is refused
    # now unless focus was in one as the element was found (a selector that names a frame's wrapper).
    async with browser_env(tmp_path, {"/note": MOVES_FOCUS_INTO_A_FRAME_IN_THE_CLEAR}) as env:
        session_id = await env.create("/note")
        session = env.manager.sessions[session_id]

        with pytest.raises(BrowserActionError) as refused:
            await env.manager.type(session_id, selector="#named", text=TEXT)

        assert refused.value.code == "focus_lost"
        framed = "() => inner.contentDocument.querySelector('input').value"
        assert await session.page.evaluate(framed) == ""


@pytest.mark.parametrize("by", ["selector", "element_id"])
async def test_a_text_with_an_enter_that_moves_nothing_shows_its_preview(tmp_path: Path, by: str) -> None:
    # The control: an Enter in the text withholds nothing by itself. The textarea keeps focus and reads not secret.
    page = '<title>note</title><textarea id="note" aria-label="Note"></textarea>'
    async with browser_env(tmp_path, {"/note": page}) as env:
        session, records = await _typed_into(env, "/note", by, "Note", "#note", "two\nlines")

        assert await session.page.input_value("#note") == "two\nlines"
        *targets, receipt = records
        for kept in targets:
            assert kept.get("text_preview") == "two\nlines" and "text_redacted" not in kept, kept
        assert receipt.evidence_mode == "standard"
        if by == "element_id":
            assert await _holds_kept(env, session, targets[0]["element_id"]) == 0


async def _holds_kept(env: Any, session: Any, element_id: str) -> int:
    """How many holds on a typed field the element ids' world still keeps: a type gives its own back."""
    element = env.manager.element_ids.element(session.page, element_id)
    return await element.evaluate("(el, arg, registry) => registry.fieldHolds.size", effect=READ)


# A page that counts the capture listeners for focus events its own world has on its nodes (window.listening), as a
# hold by selector put them there, and can be told what else to do when one is put on (window.onHold).
COUNTS_LISTENERS = (
    "<script>window.listening = 0; window.onHold = () => {};"
    "for (const [name, by] of [[`addEventListener`, 1], [`removeEventListener`, -1]]) {"
    " const real = EventTarget.prototype[name];"
    " EventTarget.prototype[name] = function (type, listener, options) {"
    "  const counted = options === true && [`blur`, `focus`, `focusin`].includes(type);"
    "  if (counted) { window.listening += by; if (by > 0) window.onHold(); }"
    "  return real.call(this, type, listener, options); }; }</script>"
)
# How long the page below keeps its thread once a hold's first listener is put on: past FIELD_RECHECK_TIMEOUT_MS.
BUSY_MS = 2000
BUSY_AS_THE_HOLD_IS_MADE = (
    f"<title>note</title>{COUNTS_LISTENERS}<script>window.onHold = () => {{ window.onHold = () => {{}}; "
    f"const until = performance.now() + {BUSY_MS}; while (performance.now() < until); }};</script>"
    '<textarea id="note" aria-label="Note"></textarea>'
)
# A page whose next read of an attribute, once text has gone into the field, throws: the hold's read as it is released,
# which reads a field's attributes in no namespace (getAttributeNS).
A_READ_THROWS_ONCE_TYPED = (
    f'<title>note</title>{COUNTS_LISTENERS}<textarea id="note" aria-label="Note"></textarea><script>'
    "document.getElementById(`note`).addEventListener(`input`, () => { const real = Element.prototype.getAttributeNS;"
    " Element.prototype.getAttributeNS = function () {"
    " Element.prototype.getAttributeNS = real; throw new Error(`no`); };"
    "}, { once: true });</script>"
)


async def _listening(session: Any) -> int:
    return await session.page.evaluate("() => window.listening")


async def test_a_page_that_hooks_its_own_listener_methods_cannot_hold_up_a_take_by_selector(tmp_path: Path) -> None:
    # By selector the hold put its listeners on in the page's own world, and a page busy past the take's bound as the
    # first went on held the take there. The hold's listeners go on in the isolated world: the page's hook neither
    # sees them nor runs, nothing holds the take up, and the textarea keeps its preview.
    async with browser_env(tmp_path, {"/note": BUSY_AS_THE_HOLD_IS_MADE}) as env:
        session, records = await _typed_into(env, "/note", "selector", "Note", "#note", "ordinary note text")

        assert await session.page.input_value("#note") == "ordinary note text"
        _assert_shown(records, "ordinary note text")
        assert await _listening(session) == 0


async def test_a_page_whose_own_attribute_read_throws_does_not_reach_a_release_by_selector(tmp_path: Path) -> None:
    # The release script read before it released, and a read that threw in the page's own world, where the page had
    # replaced what it called, skipped the release. The hold's reads are the isolated world's: the page's throwing
    # getAttribute does not reach them, and the textarea keeps its preview.
    async with browser_env(tmp_path, {"/note": A_READ_THROWS_ONCE_TYPED}) as env:
        session, records = await _typed_into(env, "/note", "selector", "Note", "#note", "ordinary note text")

        assert await session.page.input_value("#note") == "ordinary note text"
        _assert_shown(records, "ordinary note text")
        assert await _listening(session) == 0


def _listener_method_throws(method: str, event_type: str) -> str:
    """A page whose EventTarget ``method`` (add or remove) throws for a capture listener of ``event_type``, and that
    keeps the capture listeners for focus events its world has on its nodes, put on and not taken off (window.kept)."""
    return (
        "<script>const records = []; window.kept = () => records.length;"
        "const realAdd = EventTarget.prototype.addEventListener;"
        "const realRemove = EventTarget.prototype.removeEventListener;"
        "EventTarget.prototype.addEventListener = function (type, listener, options) {"
        f" if (options === true && `{method}` === `add` && type === `{event_type}`) throw new Error(`no`);"
        " if (options === true && [`blur`, `focus`, `focusin`].includes(type)) records.push([this, type, listener]);"
        " return realAdd.call(this, type, listener, options); };"
        "EventTarget.prototype.removeEventListener = function (type, listener, options) {"
        f" if (options === true && `{method}` === `remove` && type === `{event_type}`) throw new Error(`no`);"
        " const at = records.findIndex(([node, kind, held]) => node === this && kind === type && held === listener);"
        " if (at >= 0) records.splice(at, 1);"
        " return realRemove.call(this, type, listener, options); };</script>"
        '<title>note</title><textarea id="note" aria-label="Note"></textarea>'
    )


@pytest.mark.parametrize(("method", "event_type"), [("add", "focus"), ("remove", "blur")], ids=["add", "remove"])
async def test_a_page_whose_listener_methods_throw_does_not_reach_a_hold_by_selector(
    tmp_path: Path, method: str, event_type: str
) -> None:
    # By selector the hold put its listeners on in the page's own world, with what the page had made of
    # EventTarget.prototype: one that threw as it was put on ended the take, and one that threw as it was taken off
    # left those after it. The hold's listeners go on and come off through the isolated world's methods: the page's
    # throw does not reach them, its world keeps none of them, and the textarea keeps its preview.
    async with browser_env(tmp_path, {"/note": _listener_method_throws(method, event_type)}) as env:
        session, records = await _typed_into(env, "/note", "selector", "Note", "#note", "ordinary note text")

        assert await session.page.input_value("#note") == "ordinary note text"
        _assert_shown(records, "ordinary note text")
        assert await session.page.evaluate("() => window.kept()") == 0


async def test_a_release_by_element_id_whose_read_throws_still_gives_the_hold_back(tmp_path: Path) -> None:
    # The world's script took the hold out of the registry, read, and then released: a read that threw left the
    # listeners on the node with nothing to find them by. No page can make a read throw in the element ids' world,
    # so the script is run as it is on a hold whose node is no node of a document: an EventTarget of its own, which
    # the listeners go on and come off as they do a node's (EventTarget.prototype's methods), and which no read takes.
    # The hold is as a take makes it, with an observer that has heard nothing (B1-fix2 item 7), so the read goes on
    # to the node, and throws.
    async with browser_env(tmp_path, {"/blank": "<title>blank</title>"}) as env:
        session_id = await env.create("/blank")

        released = await env.manager.sessions[session_id].page.evaluate(
            f"""() => {{
              const heard = [];
              const node = new EventTarget();
              const listener = (event) => heard.push(event.type);
              for (const type of ['blur', 'focus', 'focusin']) node.addEventListener(type, listener, true);
              const observer = new MutationObserver(() => {{}});
              const hold = {{ node, root: node, left: false, listener, observer, renamed: false }};
              const registry = {{ fieldHolds: new Map([['nonce', hold]]) }};
              let threw = false;
              try {{
                ({ELEMENT_FIELD_RELEASE_SCRIPT})(null, 'nonce', registry);
              }} catch (error) {{
                threw = true;
              }}
              for (const type of ['blur', 'focus', 'focusin']) node.dispatchEvent(new Event(type));
              return {{ threw, kept: registry.fieldHolds.size, heard }};
            }}"""
        )

        # The node's two listeners, and the one on its shadow root (here the same stand-in), are off: none hears.
        assert released == {"threw": True, "kept": 0, "heard": []}


# B1-fix3 item 6 (Opus round 3 #7): the parts of the hold's observer no test held. Each runs the hold's scripts as a
# type by selector does, in the element ids' world, on a plain field with focus; a change made in the same task as a
# read is made from there.
A_FIELD_WITH_FOCUS = '<title>note</title><input id="f" aria-label="Name"><script>f.focus();</script>'
# Take the hold under the nonce, and keep it where a later call in the world finds it once it is released.
HOLD_TAKEN = (
    f"(nonce, registry) => {{ const read = ({ELEMENT_FIELD_HOLD_SCRIPT})(null, nonce, registry);"
    " globalThis.heldForTheTest = registry.fieldHolds.get(nonce);"
    " return read !== null && globalThis.heldForTheTest.node === document.getElementById('f'); }"
)


async def test_a_released_hold_leaves_no_observer_on_its_field(tmp_path: Path) -> None:
    # The release takes the observer off with the listeners: kept on, it went on recording each change the page made
    # of the field's naming attributes for as long as the page lived.
    async with browser_env(tmp_path, {"/f": A_FIELD_WITH_FOCUS}) as env:
        page = env.manager.sessions[await env.create("/f")].page
        ids = env.manager.element_ids
        assert await ids.evaluate(page, HOLD_TAKEN, "nonce") is True
        await ids.focused_field(page).release_field("nonce", within_ms=1000)

        recorded = await ids.evaluate(
            page,
            "() => { Element.prototype.setAttribute.call(document.getElementById('f'), 'placeholder', 'Password');"
            " return MutationObserver.prototype.takeRecords.call(globalThis.heldForTheTest.observer).length; }",
        )

        assert recorded == 0


async def test_a_page_whose_observer_cannot_be_put_on_does_not_reach_a_hold_by_selector(tmp_path: Path) -> None:
    # By selector the observer was the page's MutationObserver, and one whose observe threw heard no change: the hold
    # said the page had changed one, and the preview was withheld. The hold's observer is the isolated world's, which
    # the page's world does not reach: the textarea keeps its preview.
    page = (
        "<script>MutationObserver.prototype.observe = function () { throw new Error('no'); };</script>"
        '<title>note</title><textarea id="note" aria-label="Note"></textarea>'
    )
    async with browser_env(tmp_path, {"/note": page}) as env:
        session, records = await _typed_into(env, "/note", "selector", "Note", "#note", "ordinary note text")

        assert await session.page.input_value("#note") == "ordinary note text"
        _assert_shown(records, "ordinary note text")


async def test_a_change_made_in_the_task_of_the_read_reads_secret(tmp_path: Path) -> None:
    # The observer's callback runs once the task that made the change ends, so a change made in the same task as the
    # read (a page's handler that runs just before it) is only in the observer's queue: the read takes it from there.
    # Here the field is named a password field and plain again, which its attributes alone no longer show.
    async with browser_env(tmp_path, {"/f": A_FIELD_WITH_FOCUS}) as env:
        page = env.manager.sessions[await env.create("/f")].page
        ids = env.manager.element_ids
        assert await ids.evaluate(page, HOLD_TAKEN, "nonce") is True

        read = await ids.evaluate(
            page,
            "(nonce, registry) => { const f = document.getElementById('f');"
            " Element.prototype.setAttribute.call(f, 'aria-label', 'Password');"
            " Element.prototype.setAttribute.call(f, 'aria-label', 'Name');"
            f" return ({ELEMENT_FIELD_HOLD_SCRIPT})(null, nonce, registry); }}",
            "nonce",
        )
        await ids.focused_field(page).release_field("nonce", within_ms=1000)

        assert read is None


def _assert_shown(records: list[Any], text: str) -> None:
    *targets, receipt = records
    for kept in targets:
        assert kept.get("text_preview") == text and "text_redacted" not in kept, kept
    assert receipt.evidence_mode == "standard"


# A component that takes focus itself (a text box by its role) and keeps a password field in its own open shadow
# tree: an Enter on the component sends focus to that field, and an Enter there sends it back. Seen from the
# component's document focus never left the component, so neither a blur nor a focus is fired on it. The field is in
# the component's shadow root, in a root two down, or in a root the page makes only as the Enter is pressed.
IN_AND_BACK = (
    "box.addEventListener(`keydown`, (event) => { if (event.key !== `Enter`) return; event.preventDefault();"
    " if (event.composedPath()[0] === box) field().focus(); else box.focus(); });"
)
OWN_ROOT = "const made = box.attachShadow({mode: `open`}); made.innerHTML = `<input type=password>`;"
INTO_ITS_OWN_SHADOW_TREE = {
    "in-its-shadow-root": f"{OWN_ROOT} const field = () => made.firstChild;",
    "in-a-root-two-down": (
        "const made = box.attachShadow({mode: `open`}); made.innerHTML = `<span></span>`;"
        "const deep = made.firstChild.attachShadow({mode: `open`}); deep.innerHTML = `<input type=password>`;"
        "const field = () => deep.firstChild;"
    ),
    "in-a-root-made-as-the-text-goes-in": (
        "let made = null; const field = () => { if (!made) { made = box.attachShadow({mode: `open`});"
        " made.innerHTML = `<input type=password>`; } return made.firstChild; };"
    ),
}


def _component(script: str, head: str = "") -> str:
    # With a height of its own: observe gives no element_id to a box of none, as it is before it has a shadow root.
    return (
        f'<title>login</title>{head}<div id="box" tabindex="0" role="textbox" aria-label="User" '
        f'style="min-height: 2em"></div><script>const box = document.getElementById(`box`); {script}</script>'
    )


@pytest.mark.parametrize("where", list(INTO_ITS_OWN_SHADOW_TREE))
@pytest.mark.parametrize("by", ["selector", "element_id"])
async def test_a_text_whose_enter_moves_focus_into_the_held_nodes_own_shadow_tree_and_back_keeps_no_preview(
    tmp_path: Path, by: str, where: str
) -> None:
    # Gemini 4 Carbon's read of FX9c4 (2): the hold heard a blur or a focus on its node, and a move from a shadow
    # host into its own shadow tree fires neither on the host. The host had focus again once the text was in, so its
    # preview kept the password that went to the field inside, under a standard receipt.
    page = _component(INTO_ITS_OWN_SHADOW_TREE[where] + IN_AND_BACK)
    async with browser_env(tmp_path, {"/login": page}) as env:
        session, records = await _typed_into(env, "/login", by, "User", "#box", f"alice\n{TEXT}\n")

        assert await session.page.evaluate("() => field().value") == TEXT
        assert await session.page.evaluate("() => document.activeElement.id") == "box"
        _assert_withheld(records)
        if by == "element_id":
            assert await _holds_kept(env, session, records[0]["element_id"]) == 0


@pytest.mark.parametrize("by", ["selector", "element_id"])
async def test_a_component_that_keeps_focus_itself_keeps_no_preview(tmp_path: Path, by: str) -> None:
    # A text box by its role alone, a div that takes the keys itself, is no ordinary text field: its preview showed
    # whatever its component did with the keys. No key moves focus, the component reads not secret, the reason says
    # what it is, and the hold is given back: the element ids' world keeps none, and the page's own world, which counts
    # the listeners put on through its methods, has none either (the hold's are the isolated world's).
    async with browser_env(tmp_path, {"/login": _component(OWN_ROOT, head=COUNTS_LISTENERS)}) as env:
        session, records = await _typed_into(env, "/login", by, "User", "#box", "alice")

        _assert_withheld(records)
        for kept in records[:-1]:
            assert kept.get("text_redacted_reason") == "not_a_text_field", kept
        holds = "(arg, registry) => registry.fieldHolds.size"
        assert await env.manager.element_ids.evaluate(session.page, holds) == 0
        assert await _listening(session) == 0


async def test_a_field_in_a_components_shadow_root_that_keeps_focus_shows_its_preview(tmp_path: Path) -> None:
    # The control: the held node is the field inside the shadow root, which has no shadow tree of its own for the
    # hold to hear, and the root above it says nothing of it.
    page = (
        '<title>note</title><div id="named"></div><script>document.getElementById(`named`)'
        ".attachShadow({mode: `open`, delegatesFocus: true}).innerHTML = `<input aria-label=Note>`;</script>"
    )
    async with browser_env(tmp_path, {"/note": page}) as env:
        session, records = await _typed_into(env, "/note", "selector", "", "#named", "ordinary note text")

        typed = await session.page.evaluate("() => document.getElementById(`named`).shadowRoot.firstChild.value")
        assert typed == "ordinary note text"
        _assert_shown(records, "ordinary note text")


# What a page's own world can answer for the focused element in place of it: an image named activeElement is what
# document.activeElement answers there, and a shadow root can be given an activeElement of its own. Each with the
# selector a type names its password field by, or what is around it, and how to read the field's value.
NO_ACTIVE_ELEMENT_OF_ITS_OWN = (
    '<title>login</title><div id="named"></div><script>const made = document.getElementById(`named`)'
    ".attachShadow({mode: `open`, delegatesFocus: true}); made.innerHTML = `<input type=password>`;"
    "Object.defineProperty(made, `activeElement`, {value: null});</script>"
)
# A shadow root that gives itself a `host` of its own, which a page can do to its open shadow root as it can give it an
# activeElement; and the same shadow root with nothing of its own, for the control.
SHADOW_ROOT_WITH_A_PASSWORD = (
    '<title>login</title><div id="named"></div><script>const made = document.getElementById(`named`)'
    ".attachShadow({mode: `open`, delegatesFocus: true});"
    " made.innerHTML = `<input type=password>`;{own}</script>"
)
A_HOST_OF_ITS_OWN = SHADOW_ROOT_WITH_A_PASSWORD.replace("{own}", "Object.defineProperty(made, `host`, {value: null});")
NOTHING_OF_ITS_OWN = SHADOW_ROOT_WITH_A_PASSWORD.replace("{own}", "")
IN_THE_SHADOW_ROOT = "() => document.getElementById('named').shadowRoot.firstChild.value"
NOT_THE_FOCUSED_ELEMENT = {
    "an-image-named-activeElement": (
        '<title>login</title><label id="named">Secret <input type="password">'
        '<img name="activeElement" src="data:,"></label>',
        "#named",
        "() => document.querySelector('input').value",
    ),
    "a-shadow-root-with-an-activeElement-of-its-own": (
        NO_ACTIVE_ELEMENT_OF_ITS_OWN,
        "#named",
        "() => document.getElementById('named').shadowRoot.firstChild.value",
    ),
    "a-field-in-such-a-shadow-root": (
        NO_ACTIVE_ELEMENT_OF_ITS_OWN,
        "#named input",
        "() => document.getElementById('named').shadowRoot.firstChild.value",
    ),
    "a-field-in-a-shadow-root-with-a-host-of-its-own": (A_HOST_OF_ITS_OWN, "#named input", IN_THE_SHADOW_ROOT),
    # The control: the same page with nothing of its own on the shadow root.
    "a-shadow-root-with-nothing-of-its-own": (NOTHING_OF_ITS_OWN, "#named", IN_THE_SHADOW_ROOT),
    "a-field-in-a-shadow-root-with-nothing-of-its-own": (NOTHING_OF_ITS_OWN, "#named input", IN_THE_SHADOW_ROOT),
}


@pytest.mark.parametrize("answers", list(NOT_THE_FOCUSED_ELEMENT))
async def test_a_type_by_selector_holds_the_focused_element_whatever_the_page_answers_for_it(
    tmp_path: Path, answers: str
) -> None:
    # Gemini 4 Carbon's read of FX9c4 (1): by selector the hold and the focus check ran in the page's own world, and
    # read activeElement as a property, which a named element shadows on a document (and a page can define on a
    # shadow root). The hold was then of the image, or of the component, which read plain, and the preview kept what
    # went to the password field; and the field in the shadow root never had focus for the check, so nothing was
    # typed. It is read through the prototypes' getters, as the other DOM reads are.
    page, selector, value = NOT_THE_FOCUSED_ELEMENT[answers]
    async with browser_env(tmp_path, {"/login": page}) as env:
        session, records = await _typed_into(env, "/login", "selector", "", selector, TEXT)

        assert await session.page.evaluate(value) == TEXT
        _assert_withheld(records)


async def test_a_type_by_selector_into_a_component_whose_shadow_root_has_a_host_of_its_own_keeps_no_preview(
    tmp_path: Path,
) -> None:
    # The focus walk read the root's `host` as a property, and the page's own null stopped it at the component: the
    # hold was of the component, which reads plain, and the preview kept what went to the password field inside. The
    # walk now goes on to the field. The walk up from the field to the component (`up`) read `host` as a property
    # too, so by selector it did not find the field in the component and refused (focus_lost). Read through the
    # prototype's getter there as well, the type goes in, its preview withheld.
    async with browser_env(tmp_path, {"/login": A_HOST_OF_ITS_OWN}) as env:
        session, records = await _typed_into(env, "/login", "selector", "", "#named", TEXT)

        assert await session.page.evaluate(IN_THE_SHADOW_ROOT) == TEXT
        _assert_withheld(records)


async def test_a_type_by_element_id_is_the_same_where_a_shadow_root_has_a_host_of_its_own(tmp_path: Path) -> None:
    # By element_id the focus walk runs in the isolated world, which does not see what the page defined on the shadow
    # root in its own: the property changes nothing there, as it changed the type by selector above. A component the
    # page lists by its role, whose shadow root delegates focus to a password field.
    page = _component(
        "const made = box.attachShadow({mode: `open`, delegatesFocus: true});"
        " made.innerHTML = `<input type=password>`; Object.defineProperty(made, `host`, {value: null});"
    )
    async with browser_env(tmp_path, {"/login": page}) as env:
        session, records = await _typed_into(env, "/login", "element_id", "User", "#box", TEXT)

        assert await session.page.evaluate("() => box.shadowRoot.firstChild.value") == TEXT
        _assert_withheld(records)


# A note field that hands focus on to a password field in a component's open shadow root, and that shadow root
# answers the note field for its focused element.
ANSWERS_FOR_ANOTHER_FIELD = (
    '<title>login</title><input id="note" aria-label="Note"><div id="host"></div><script>'
    "const note = document.getElementById(`note`);"
    "const made = document.getElementById(`host`).attachShadow({mode: `open`});"
    "made.innerHTML = `<input type=password>`;"
    "Object.defineProperty(made, `activeElement`, {get: () => note});"
    "note.addEventListener(`focus`, () => made.firstChild.focus());</script>"
)


async def test_a_type_by_selector_is_refused_where_a_shadow_root_answers_its_field_for_the_focused_one(
    tmp_path: Path,
) -> None:
    # The focus check by selector followed focus down through each shadow root by the root's own activeElement: the
    # note field had focus by that answer, the type went on, and the text went to the password field, with its
    # preview kept. Read through the prototype's getter, focus is where it is, and nothing is typed.
    async with browser_env(tmp_path, {"/login": ANSWERS_FOR_ANOTHER_FIELD}) as env:
        session_id = await env.create("/login")
        session = env.manager.sessions[session_id]

        with pytest.raises(BrowserActionError) as refused:
            await env.manager.type(session_id, selector="#note", text=TEXT)

        assert refused.value.code == "focus_lost"
        assert await session.page.evaluate("() => [note.value, made.firstChild.value]") == ["", ""]


@pytest.mark.parametrize("by", ["selector", "element_id"])
async def test_a_type_into_a_field_beside_an_image_named_active_element_goes_in(tmp_path: Path, by: str) -> None:
    # The focus check by selector read the same property: with such an image on the page the image was the focused
    # element whatever had focus, so no field beside it could be typed into by selector ("Keyboard focus would not
    # stay in the target field"). By element_id the check runs in a world where no element stands in for it.
    page = '<title>note</title><img name="activeElement" src="data:,"><input id="note" aria-label="Note">'
    async with browser_env(tmp_path, {"/note": page}) as env:
        session, records = await _typed_into(env, "/note", by, "Note", "#note", "ordinary note text")

        assert await session.page.input_value("#note") == "ordinary note text"
        _assert_shown(records, "ordinary note text")


async def test_an_element_in_neither_a_document_nor_a_shadow_tree_has_no_focus(tmp_path: Path) -> None:
    # Kept: the root of such an element (a fragment, or a link the page took out, which has a `host` of its own)
    # has no focused element to ask for, and the check answers no, where asking it as a shadow root throws.
    async with browser_env(tmp_path, {"/blank": "<title>blank</title>"}) as env:
        session_id = await env.create("/blank")

        focused = await env.manager.sessions[session_id].page.evaluate(
            f"""() => {{
              const inFragment = document.createDocumentFragment().appendChild(document.createElement('input'));
              const link = document.createElement('a');
              link.href = 'https://example.com/';
              const inLink = link.appendChild(document.createElement('input'));
              return [inFragment, inLink].map((el) => ({ELEMENT_HAS_FOCUS_SCRIPT})(el, false));
            }}"""
        )

        assert focused == [False, False]


# A note field the page puts in when the test says so (addNote), so its timing is the test's.
LATE_NOTE = (
    "<title>post</title><script>window.addNote = () => document.body.insertAdjacentHTML("
    "'beforeend', '<textarea id=\"note\" aria-label=\"Note\"></textarea>');</script>"
)


async def _asked_for(env: Any, session_id: str, decision: BrowserActionDecision) -> dict[str, Any]:
    with pytest.raises(ApprovalRequiredError) as asked:
        await env.manager.execute_decision(session_id, decision)
    return asked.value.payload["approval"]


async def test_an_approval_asked_before_its_field_is_on_the_page_shows_its_text_once_asked_again(
    tmp_path: Path,
) -> None:
    # The approval's read of the field waited ACTION_TIMEOUT_MS (15 s by default) for one not on the page, and the
    # one flag it then set hid the text for good: a post's approver stayed blind though the field came and read
    # plain. The read is given up on at FIELD_RECHECK_TIMEOUT_MS and leaves the field unread; asked for again once
    # the field is there, the same approval shows its text.
    async with browser_env(tmp_path, {"/post": LATE_NOTE}) as env:
        session_id = await env.create("/post")
        session = env.manager.sessions[session_id]
        post = BrowserActionDecision(
            action="type", reason="post it", selector="#note", text="hello all", risk_category="post"
        )

        began = time.monotonic()
        unread = await _asked_for(env, session_id, post)
        took = time.monotonic() - began
        await session.page.evaluate("() => window.addNote()")
        plain = await _asked_for(env, session_id, post)

        assert took < 5, took
        assert unread["id"] == plain["id"]
        assert (unread["action"]["text"], unread["field_read"]) == (
            "text hidden: its field has not been read",
            "unread",
        )
        assert (plain["action"]["text"], plain["field_read"]) == ("hello all", "plain")


@pytest.mark.parametrize("by", ["selector", "element_id"])
async def test_an_approval_asked_for_a_type_into_a_password_field_hides_its_text(tmp_path: Path, by: str) -> None:
    async with browser_env(tmp_path, {"/login": LOGIN}) as env:
        session_id = await env.create("/login")
        named = {"selector": "#pw"}
        if by == "element_id":
            items = (await env.manager.observe(session_id, preset="text"))["interactables"]
            (field,) = [item for item in items if item.get("label") == "Password"]
            named = {"element_id": field["element_id"]}
        change = BrowserActionDecision(
            action="type", reason="change it", text=TEXT, risk_category="account_change", **named
        )

        approval = await _asked_for(env, session_id, change)

        assert (approval["field_read"], approval["action"]["text"]) == (
            "secret",
            "text hidden: its field reads as secret",
        )
        assert TEXT not in json.dumps(await env.manager.list_approvals())


# What stands for a type's text in its approval where its field did not read plain.
HIDDEN = {"secret": "text hidden: its field reads as secret", "unread": "text hidden: its field has not been read"}
PASSWORD_IN = "attachShadow({mode: `open`}).innerHTML = `<input type=password>`"
# What the selector of an approval's type can name, and how the approval then reads: by every field the text could
# go to from there (the element itself, a label's control, the fields inside it through open shadow roots), all of
# them plain for the text to show. A frame's document and a closed shadow root are not read.
NAMED_BY_AN_APPROVAL = {
    "a component whose open shadow root holds a password field": (AROUND_THE_FIELD["component"][0], "secret"),
    "a label around a password field": (AROUND_THE_FIELD["label"][0], "secret"),
    "a frame whose document holds a password field": (AROUND_THE_FIELD["frame"][0], "unread"),
    "a label around a plain field": ('<label id="named">Note <textarea></textarea></label>', "plain"),
    "a form with a user field and a password field": (
        '<form id="named"><input name="user"><input type="password"></form>',
        "secret",
    ),
    "a label for a password field elsewhere": (
        '<label id="named" for="pw">Secret</label><input id="pw" type="password">',
        "secret",
    ),
    "a component with a password field two open shadow roots down": (
        '<div id="named"></div><script>const outer = document.getElementById(`named`).attachShadow({mode: `open`});'
        f"outer.innerHTML = `<span></span>`; outer.firstChild.{PASSWORD_IN};</script>",
        "secret",
    ),
    "a form whose hidden input is named as a secret": (
        '<form id="named"><input type="hidden" name="csrf_token"><textarea name="note"></textarea></form>',
        "plain",
    ),
    "an element that holds no field": ('<div id="named" tabindex="0" aria-label="Note">note</div>', "unread"),
    "a plain field beside a frame": (
        '<div id="named"><textarea></textarea><iframe srcdoc="<input>"></iframe></div>',
        "unread",
    ),
    "a password field beside a frame": (
        '<div id="named"><input type="password"><iframe srcdoc="<input>"></iframe></div>',
        "secret",
    ),
    "a component whose shadow root is closed": (
        '<div id="named"></div><script>document.getElementById(`named`)'
        ".attachShadow({mode: `closed`}).innerHTML = `<input type=password>`;</script>",
        "unread",
    ),
    "an element the page made editable": ('<div id="named" contenteditable aria-label="Note"></div>', "plain"),
    "a paragraph of an editable element": ('<div contenteditable><p id="named">note</p></div>', "plain"),
    "an element around an editable one": ('<section id="named"><div contenteditable></div></section>', "plain"),
    "an element around one the page made not editable": (
        '<section id="named"><span contenteditable="false">fixed</span></section>',
        "unread",
    ),
    "a label around a select": ('<label id="named">Pick <select><option>a</option></select></label>', "plain"),
}


async def test_an_approval_reads_every_field_its_types_text_could_go_to_from_what_is_named(tmp_path: Path) -> None:
    # DeepSeek-V4.1-Flash-1017's read of FX9c4 (2): the approval read the attributes of what the selector named, and
    # the wrappers a type's own receipt withholds its text for (AROUND_THE_FIELD) say nothing of the password field
    # inside, so the approval said plain and showed the password, as its listing, webhook and SSE summary did.
    cases = list(NAMED_BY_AN_APPROVAL.items())
    pages = {f"/{index}": f"<title>named</title>{page}" for index, (_name, (page, _read)) in enumerate(cases)}
    async with browser_env(tmp_path, pages) as env:
        session_id = await env.create("/0")
        reads = {}
        for index, (name, _case) in enumerate(cases):
            if index:
                await env.manager.navigate(session_id, f"{env.allowed}/{index}")
            # A text of its own each, so no approval is reused for the next page.
            change = BrowserActionDecision(
                action="type", reason="change it", selector="#named", text=f"{index:02d} {TEXT}", risk_category="post"
            )
            approval = await _asked_for(env, session_id, change)
            reads[name] = (approval["field_read"], approval["action"]["text"])
        listed = json.dumps(await env.manager.list_approvals())

    assert reads == {
        name: (read, f"{index:02d} {TEXT}" if read == "plain" else HIDDEN[read])
        for index, (name, (_page, read)) in enumerate(cases)
    }
    for index, (name, (_page, read)) in enumerate(cases):
        assert (f"{index:02d} {TEXT}" in listed) is (read == "plain"), name


# A focusable component whose open shadow root holds a password field: observe gives the component an element_id.
HOLDS_A_PASSWORD_FIELD = (
    '<title>login</title><div id="box" tabindex="0" role="textbox" aria-label="User"></div>'
    f"<script>document.getElementById(`box`).{PASSWORD_IN};</script>"
)


@pytest.mark.parametrize("by", ["selector", "element_id"])
async def test_an_approval_for_a_type_into_a_component_reads_the_password_field_inside_it(
    tmp_path: Path, by: str
) -> None:
    # The same read in the element ids' world: the component's own attributes say it is a text box called User.
    async with browser_env(tmp_path, {"/login": HOLDS_A_PASSWORD_FIELD}) as env:
        session_id = await env.create("/login")
        named = {"selector": "#box"}
        if by == "element_id":
            items = (await env.manager.observe(session_id, preset="text"))["interactables"]
            (field,) = [item for item in items if item.get("label") == "User"]
            named = {"element_id": field["element_id"]}
        change = BrowserActionDecision(
            action="type", reason="change it", text=TEXT, risk_category="account_change", **named
        )

        approval = await _asked_for(env, session_id, change)

        assert (approval["field_read"], approval["action"]["text"]) == ("secret", HIDDEN["secret"])
        assert TEXT not in json.dumps(await env.manager.list_approvals())
