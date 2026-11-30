"""Which fields keep a type's preview, in Chromium, through the real BrowserManager, pipeline and witness store.

A type's text was shown back wherever the node its keys went to read as not secret: a select's type-ahead, a button,
a checkbox, a read-only field, a div that takes the keys itself, the body, a wrapper that took focus, and a
contenteditable host whose closed shadow root holds a password field that took every key. Now the preview comes back
only where every read of that node says an ordinary text field: a text input (a date or time one too) or a textarea
that is read-write, or a contenteditable editing host with no closed shadow root, read through the page's CDP session.
Every record of a type whose text is withheld says why (`text_redacted_reason`). Only the page server is local
(test_allowed_hosts_navigation's harness).
"""

from __future__ import annotations

import secrets
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tests._chromium import requires_chromium
from tests.test_allowed_hosts_navigation import (  # noqa: F401 - _shared_chromium: that module's autouse browser
    _Handler,
    _shared_chromium,
    browser_env,
)
from tests.test_secret_field_receipts_chromium import (
    IN_AND_BACK,
    INTO_ITS_OWN_SHADOW_TREE,
    TEXT,
    _assert_shown,
    _assert_withheld,
    _typed_into,
)

pytestmark = [requires_chromium, pytest.mark.asyncio(loop_scope="module")]

TYPED = "alice"
BOTH = ["selector", "element_id"]


def _assert_withheld_by(records: list[Any], reason: str) -> None:
    """Withheld everywhere, under a restricted receipt, and every record of the target says why."""
    _assert_withheld(records)
    for kept in records[:-1]:
        assert kept.get("text_redacted_reason") == reason, kept


# What takes keys and is no ordinary text field, each named by the selector #t or the label "Pick".
NOT_TEXT_FIELDS = {
    "a checkbox": '<input id="t" type="checkbox" aria-label="Pick">',
    "a color input": '<input id="t" type="color" aria-label="Pick">',
    "a range input": '<input id="t" type="range" aria-label="Pick">',
    "a select's type-ahead": '<select id="t" aria-label="Pick"><option>alpha</option><option>alice</option></select>',
    "a button": '<button id="t" aria-label="Pick">Go</button>',
    "a link": '<a id="t" href="#here" aria-label="Pick">here</a>',
    "a read-only text input": '<input id="t" readonly aria-label="Pick">',
}


@pytest.mark.parametrize("shape", list(NOT_TEXT_FIELDS))
@pytest.mark.parametrize("by", BOTH)
async def test_a_type_into_a_field_that_is_no_ordinary_text_field_keeps_no_preview(
    tmp_path: Path, by: str, shape: str
) -> None:
    async with browser_env(tmp_path, {"/f": f"<title>f</title>{NOT_TEXT_FIELDS[shape]}"}) as env:
        session, records = await _typed_into(env, "/f", by, "Pick", "#t", TYPED)

        assert await session.page.evaluate("() => document.activeElement.id") == "t"
        _assert_withheld_by(records, "not_a_text_field")


# What took focus in place of the field: the body, and three wrappers, each around a plain field that never gets the
# keys (an overlay over the field, a field that hands its focus to its form, a field the pointer passes through), and
# each with the label a type by element_id finds it by.
WRAPPERS = {
    "the body": ("<p>nothing to type into</p>", "body", None),
    "a wrapper an overlay covers its field in": (
        '<div id="t" tabindex="0" role="group" aria-label="Pick" style="position: relative; display: inline-block;'
        ' padding: 6px"><input id="inner" aria-label="Inner"><div style="position: absolute; inset: 0"></div></div>',
        "#t",
        "Pick",
    ),
    "a form its field hands focus to": (
        '<form id="t" tabindex="-1" role="group" aria-label="Pick"><input id="inner" aria-label="Inner"'
        ' onfocus="this.form.focus()"></form>',
        "#t",
        "Pick",
    ),
    "a wrapper its field lets the pointer through to": (
        '<div id="t" tabindex="0" role="group" aria-label="Pick" style="display: inline-block; padding: 6px">'
        '<input id="inner" aria-label="Inner" style="pointer-events: none"></div>',
        "#t",
        "Pick",
    ),
}
WRAPPER_CASES = [
    pytest.param(by, shape, id=f"{by}-{shape}")
    for shape, (_page, _selector, label) in WRAPPERS.items()
    for by in BOTH
    if by == "selector" or label is not None
]


@pytest.mark.parametrize(("by", "shape"), WRAPPER_CASES)
async def test_a_type_whose_focus_landed_on_what_is_around_a_field_keeps_no_preview(
    tmp_path: Path, by: str, shape: str
) -> None:
    page, selector, label = WRAPPERS[shape]
    async with browser_env(tmp_path, {"/f": f"<title>f</title>{page}"}) as env:
        session, records = await _typed_into(env, "/f", by, label or "", selector, TYPED)

        assert await session.page.evaluate("(css) => document.activeElement === document.querySelector(css)", selector)
        if shape != "the body":
            assert await session.page.input_value("#inner") == ""
        _assert_withheld_by(records, "not_a_text_field")


# Input types that take text, each as the browser resolves them (an unknown one, and `hidden ` with a space, are text).
TEXT_INPUT_TYPES = [
    "text", "Text", "foo", "hidden ", None, "search", "email", "url", "tel", "number", "date", "time", "month", "week",
    "datetime-local",
]  # fmt: skip


@pytest.mark.parametrize("input_type", TEXT_INPUT_TYPES, ids=lambda value: repr(value))
@pytest.mark.parametrize("by", BOTH)
async def test_a_type_into_a_text_input_of_each_kind_shows_its_preview(
    tmp_path: Path, by: str, input_type: str | None
) -> None:
    # The control for the rule's inputs: these kept their preview before, and keep it.
    typed = "" if input_type is None else f' type="{input_type}"'
    async with browser_env(tmp_path, {"/f": f'<title>f</title><input id="t"{typed} aria-label="Pick">'}) as env:
        _session, records = await _typed_into(env, "/f", by, "Pick", "#t", TYPED)

        _assert_shown(records, TYPED)


# Editing hosts: each keeps its preview, whatever its role, and so does one whose own open shadow root shows its text
# through a slot (only a closed root withholds). A textarea beside them, the control.
EDITORS = {
    "a contenteditable element": '<div id="t" contenteditable="true" aria-label="Pick" style="min-height: 2em"></div>',
    "one with the role textbox": (
        '<div id="t" contenteditable="true" role="textbox" aria-label="Pick" style="min-height: 2em"></div>'
    ),
    "a plaintext-only one": (
        '<div id="t" contenteditable="plaintext-only" aria-label="Pick" style="min-height: 2em"></div>'
    ),
    "one whose open shadow root shows its text through a slot": (
        '<div id="t" contenteditable="true" aria-label="Pick" style="min-height: 2em"></div>'
        "<script>t.attachShadow({mode: `open`}).innerHTML = `<slot></slot>`;</script>"
    ),
    "a textarea": '<textarea id="t" aria-label="Pick"></textarea>',
}


# Each by both drivers, the plaintext-only editor by selector.
EDITOR_CASES = [
    pytest.param(by, shape, id=f"{by}-{shape}")
    for shape in EDITORS
    for by in BOTH
    if by == "selector" or shape != "a plaintext-only one"
]


@pytest.mark.parametrize(("by", "shape"), EDITOR_CASES)
async def test_a_type_into_an_editor_shows_its_preview(tmp_path: Path, by: str, shape: str) -> None:
    async with browser_env(tmp_path, {"/f": f"<title>f</title>{EDITORS[shape]}"}) as env:
        session, records = await _typed_into(env, "/f", by, "Pick", "#t", TYPED)

        shown = (
            "() => { const t = document.getElementById('t'); return t.value === undefined ? t.textContent : t.value; }"
        )
        assert await session.page.evaluate(shown) == TYPED
        _assert_shown(records, TYPED)


# A contenteditable host with a closed shadow root: the page shows nothing past the host, which keeps focus from the
# outside while its root's password field takes every key (C1); a host focused itself, whose root shows none of its
# text, so its keys go nowhere (C3); and a real editor whose closed root shows its text through a slot (SL), which is
# withheld too: from outside, the three read the same. `window.typed` reads the password field, where there is one.
CLOSED_ROOT = "const root = t.attachShadow({mode: `closed`});"
PASSWORD_TAKES_THE_KEYS = (
    "root.innerHTML = `<input type=password>`; window.typed = () => root.firstChild.value;"
    "t.addEventListener(`focus`, () => root.firstChild.focus());"
)
CLOSED_HOSTS = {
    "its closed root's password field takes the keys": PASSWORD_TAKES_THE_KEYS,
    "its closed root shows none of its text": "root.innerHTML = `<input type=password>`;",
    "its closed root shows its text through a slot": "root.innerHTML = `<slot></slot>`;",
}


def _closed_host(script: str, *, at: str = "") -> str:
    """A contenteditable #t labelled Pick, given a closed shadow root by ``script``, at once or on the key ``at`` names
    (a keydown handler's condition), which sets window.made."""
    body = f"{CLOSED_ROOT} {script}"
    if at:
        body = (
            "window.made = false; t.addEventListener(`keydown`, (event) => {"
            f" if (window.made || !({at})) return; window.made = true; {body} }});"
        )
    return (
        '<title>f</title><div id="t" contenteditable="true" aria-label="Pick" style="min-height: 2em">light</div>'
        f"<script>{body}</script>"
    )


@pytest.mark.parametrize("shape", list(CLOSED_HOSTS))
@pytest.mark.parametrize("by", BOTH)
async def test_a_type_into_an_editing_host_with_a_closed_shadow_root_keeps_no_preview(
    tmp_path: Path, by: str, shape: str
) -> None:
    async with browser_env(tmp_path, {"/f": _closed_host(CLOSED_HOSTS[shape])}) as env:
        session, records = await _typed_into(env, "/f", by, "Pick", "#t", TYPED)

        if shape == "its closed root's password field takes the keys":
            assert await session.page.evaluate("() => window.typed()") == TYPED
        assert await session.page.evaluate("() => document.activeElement.id") == "t"
        _assert_withheld_by(records, "not_a_text_field")


# A closed root the page gives the host only once the type has begun: as the clear's Delete goes in (after the take's
# read), and as the text's first key goes in (after the read once the clear is done, so only the read before the hold
# is given back can see it), with and without a clear.
LATER = {
    "during-the-clear": ("event.key === `Delete`", True),
    "as-the-text-goes-in": ("event.key.length === 1 && !event.ctrlKey", True),
    "as-the-text-goes-in-with-no-clear": ("event.key.length === 1 && !event.ctrlKey", False),
}


@pytest.mark.parametrize("when", list(LATER))
@pytest.mark.parametrize("by", BOTH)
async def test_a_closed_root_given_to_the_host_while_the_type_runs_keeps_no_preview(
    tmp_path: Path, by: str, when: str
) -> None:
    at, clear_first = LATER[when]
    async with browser_env(tmp_path, {"/f": _closed_host(PASSWORD_TAKES_THE_KEYS, at=at)}) as env:
        session, records = await _typed_into(env, "/f", by, "Pick", "#t", TYPED, clear_first=clear_first)

        assert await session.page.evaluate("() => window.made") is True
        _assert_withheld_by(records, "not_a_text_field")


# An editor focusable by its tabindex whose page turns editing off on the text's third key and on again on its
# seventh: focus stays, every read says an editing host, and the keys in between go nowhere (Chromium 156, measured).
TOGGLED = (
    '<title>f</title><div id="t" contenteditable="true" tabindex="0" aria-label="Pick" style="min-height: 2em">'
    "</div><script>let keys = 0; t.addEventListener(`keydown`, (event) => { if (event.key.length !== 1 ||"
    " event.ctrlKey) return; keys += 1; if (keys === 3) t.contentEditable = `false`; if (keys === 7)"
    " t.contentEditable = `true`; });</script>"
)


@pytest.mark.parametrize("by", BOTH)
async def test_an_editor_switched_off_and_on_while_the_text_goes_in_keeps_no_preview(tmp_path: Path, by: str) -> None:
    async with browser_env(tmp_path, {"/f": TOGGLED}) as env:
        session, records = await _typed_into(env, "/f", by, "Pick", "#t", "abcdefghij")

        typed = await session.page.evaluate("() => t.textContent")
        assert typed != "abcdefghij" and typed.startswith("ab"), typed
        _assert_withheld_by(records, "not_read")


# An editor whose page sets contenteditable again, to the value it has, on each input: every key goes in, and the hold
# hears each setting as a change.
SETS_EDITING_AGAIN = (
    '<title>f</title><div id="t" contenteditable="true" aria-label="Pick" style="min-height: 2em"></div>'
    "<script>t.addEventListener(`input`, () => t.setAttribute(`contenteditable`, `true`));</script>"
)


@pytest.mark.parametrize("by", BOTH)
async def test_an_editor_that_sets_editing_on_again_as_each_key_goes_in_keeps_no_preview(
    tmp_path: Path, by: str
) -> None:
    async with browser_env(tmp_path, {"/f": SETS_EDITING_AGAIN}) as env:
        session, records = await _typed_into(env, "/f", by, "Pick", "#t", TYPED)

        assert await session.page.evaluate("() => t.textContent") == TYPED
        _assert_withheld_by(records, "not_read")


# By selector the type's reads were made in the page's own world, where a page can replace a prototype's getter before
# the script takes it, and answer for the node its keys go to while the browser's focus is on another. The hold is now
# taken in the controller's isolated world, on the node the browser has focused. Here document.activeElement answers
# a decoy whose focus handler sends focus on to a password field in another component's open shadow root.
ANSWERS_A_DECOY = (
    '<div id="box"></div><script>const root = box.attachShadow({mode: `open`});'
    " root.innerHTML = `<input type=password>`; window.typed = () => root.firstChild.value;"
    " t.addEventListener(`focus`, () => root.firstChild.focus());"
    " Object.defineProperty(Document.prototype, `activeElement`, {get: () => t, configurable: true});</script>"
)
DECOYS = {
    "an editor": '<div id="t" contenteditable="true" aria-label="Pick" style="min-height: 2em"></div>',
    "a textarea": '<textarea id="t" aria-label="Pick"></textarea>',
    "a text input": '<input id="t" aria-label="Pick">',
}


@pytest.mark.parametrize("decoy", list(DECOYS))
async def test_a_type_by_selector_whose_page_answers_another_focused_node_than_the_browser_keeps_no_preview(
    tmp_path: Path, decoy: str
) -> None:
    async with browser_env(tmp_path, {"/f": f"<title>f</title>{DECOYS[decoy]}{ANSWERS_A_DECOY}"}) as env:
        session, records = await _typed_into(env, "/f", "selector", "", "#t", TYPED)

        assert await session.page.evaluate("() => window.typed()") == TYPED
        _assert_withheld_by(records, "secret_field")


# More of what a page's own world can answer for, by selector: a user field whose focus handler sends focus on to the
# password field beside it, while document.activeElement answers the user field; a host whose closed shadow root holds
# a password field (focus delegated to it), which the page's world says is a read-write text input; and an editable
# iframe whose document's password field takes every key, which the page's world says is no frame where the take's
# frame check asks (by the call stack). `window.typed` reads the password field of the first two.
OWN_WORLD_ANSWERS = {
    "the user field, for focus that went on to a password field": (
        '<input id="t" aria-label="Pick" onfocus="pw.focus()"><input id="pw" type="password"><script>'
        "window.typed = () => pw.value;"
        " Object.defineProperty(Document.prototype, `activeElement`, {get: () => t, configurable: true});</script>",
        "secret_field",
    ),
    "a text input, for a host whose closed root holds a password field": (
        "<script>const tag = Object.getOwnPropertyDescriptor(Element.prototype, `tagName`).get;"
        " Object.defineProperty(Element.prototype, `tagName`, {configurable: true,"
        " get() { return this.id === `t` ? `INPUT` : tag.call(this); }});"
        " const type = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, `type`);"
        " Object.defineProperty(HTMLInputElement.prototype, `type`, {configurable: true,"
        " get() { return this.id === `t` ? `text` : type.get.call(this); }, set(value) { type.set.call(this, value); }});"
        " const matches = Element.prototype.matches; Element.prototype.matches = function (css) {"
        " return this.id === `t` && css === `:read-write` ? true : matches.call(this, css); };</script>"
        '<div id="t" tabindex="0" aria-label="Pick" style="min-height: 2em"></div><script>'
        "const root = t.attachShadow({mode: `closed`, delegatesFocus: true}); root.innerHTML = `<input type=password>`;"
        " window.typed = () => root.firstChild.value;</script>",
        "not_a_text_field",
    ),
    "no frame, for an editable iframe whose password field takes the keys": (
        "<script>const tag = Object.getOwnPropertyDescriptor(Element.prototype, `tagName`).get;"
        " Object.defineProperty(Element.prototype, `tagName`, {configurable: true, get() { const name = tag.call(this);"
        " return name === `IFRAME` && /[ .]frame \\(/.test(new Error().stack) ? `DIV` : name; }});</script>"
        '<iframe id="t" contenteditable="true" aria-label="Pick" src="/inner"></iframe>',
        "secret_field",
    ),
}
# The editable iframe's document: a password field over the whole frame, which takes focus back whenever the frame's
# window gets it.
FRAMED_PASSWORD = (
    "<title>inner</title><style>html, body { margin: 0; height: 100%; }</style>"
    '<input id="pw" type="password" style="position: fixed; inset: 0; width: 100%; height: 100%;'
    ' box-sizing: border-box"><script>addEventListener(`focus`, () => pw.focus()); pw.focus();</script>'
)


@pytest.mark.parametrize("answer", list(OWN_WORLD_ANSWERS))
async def test_a_type_by_selector_into_a_page_whose_own_world_answers_for_its_field_keeps_no_preview(
    tmp_path: Path, answer: str
) -> None:
    page, reason = OWN_WORLD_ANSWERS[answer]
    async with browser_env(tmp_path, {"/f": f"<title>f</title>{page}", "/inner": FRAMED_PASSWORD}) as env:
        session, records = await _typed_into(env, "/f", "selector", "", "#t", TYPED)

        if answer.startswith("no frame"):
            typed = await session.page.frame_locator("#t").locator("#pw").input_value()
        else:
            typed = await session.page.evaluate("() => window.typed()")
        assert typed == TYPED
        _assert_withheld_by(records, reason)


# A field in a same-origin iframe, typed into by a selector that enters the frame: the isolated world reads the frame's
# document, so a text input and an editor keep their preview, and a password field there withholds it.
INTO_THE_FRAME = "#fr >> internal:control=enter-frame >> #t"
FRAMED_FIELDS = {
    "a text input": ('<input id="t" aria-label="Pick">', None),
    "an editor": ('<div id="t" contenteditable="true" aria-label="Pick" style="min-height: 2em"></div>', None),
    "a password field": ('<input id="t" type="password" aria-label="Pick">', "secret_field"),
}


@pytest.mark.parametrize("shape", list(FRAMED_FIELDS))
async def test_a_field_in_a_same_origin_frame_is_read_where_its_keys_go(tmp_path: Path, shape: str) -> None:
    field, reason = FRAMED_FIELDS[shape]
    pages = {"/f": '<title>f</title><iframe id="fr" src="/in"></iframe>', "/in": f"<title>in</title>{field}"}
    async with browser_env(tmp_path, pages) as env:
        session, records = await _typed_into(env, "/f", "selector", "", INTO_THE_FRAME, TYPED)

        shown = "(t) => (t.value === undefined ? t.textContent : t.value)"
        assert await session.page.frame_locator("#fr").locator("#t").evaluate(shown) == TYPED
        if reason is None:
            _assert_shown(records, TYPED)
        else:
            _assert_withheld_by(records, reason)


async def test_a_field_in_a_cross_origin_frame_keeps_no_preview(tmp_path: Path) -> None:
    # The frame's document is another origin's (the same host on another port), which the isolated world cannot read.
    other = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    other.env = SimpleNamespace(pages={"/in": '<title>in</title><input id="t" aria-label="Pick">'}, fill=str)  # type: ignore[attr-defined]
    threading.Thread(target=other.serve_forever, daemon=True).start()
    try:
        frame = f'<title>f</title><iframe id="fr" src="http://localhost:{other.server_address[1]}/in"></iframe>'
        async with browser_env(tmp_path, {"/f": frame}) as env:
            session, records = await _typed_into(env, "/f", "selector", "", INTO_THE_FRAME, TYPED)

            assert await session.page.frame_locator("#fr").locator("#t").input_value() == TYPED
            _assert_withheld_by(records, "not_read")
    finally:
        other.shutdown()
        other.server_close()


# A block focusable by its tabindex inside an editor, which is not the editing host: Chromium gives focus back to the
# editor at the first key (Chromium 156, measured), and the block's preview is withheld, as it was before.
BLOCK_IN_AN_EDITOR = (
    '<title>f</title><div id="ed" contenteditable="true"><p>before</p>'
    '<div id="t" tabindex="0" aria-label="Pick">block</div><p>after</p></div>'
)


@pytest.mark.parametrize("by", BOTH)
async def test_a_block_inside_an_editor_keeps_no_preview(tmp_path: Path, by: str) -> None:
    # A guard: it passed before the change, by the hold's blur listener.
    async with browser_env(tmp_path, {"/f": BLOCK_IN_AN_EDITOR}) as env:
        _session, records = await _typed_into(env, "/f", by, "Pick", "#t", TYPED, clear_first=False)

        _assert_withheld_by(records, "not_a_text_field")


def _editing_host_component(script: str) -> str:
    """test_secret_field_receipts_chromium's component, made an editing host: a div whose role alone said text box is
    withheld by what it is now, so its test no longer shows the hold hearing focus move into its own shadow tree."""
    return (
        '<title>login</title><div id="box" contenteditable="true" tabindex="0" aria-label="User" '
        f'style="min-height: 2em"></div><script>const box = document.getElementById(`box`); {script}</script>'
    )


@pytest.mark.parametrize("where", list(INTO_ITS_OWN_SHADOW_TREE))
@pytest.mark.parametrize("by", BOTH)
async def test_an_editors_enter_that_moves_focus_into_its_own_shadow_tree_and_back_keeps_no_preview(
    tmp_path: Path, by: str, where: str
) -> None:
    # A guard: it passed before the change. The editor reads as an editing host with no closed root at every read, so
    # only the hold's listener on its own open shadow root hears focus leave it for the password field.
    page = _editing_host_component(INTO_ITS_OWN_SHADOW_TREE[where] + IN_AND_BACK)
    async with browser_env(tmp_path, {"/login": page}) as env:
        session, records = await _typed_into(env, "/login", by, "User", "#box", f"alice\n{TEXT}\n")

        assert await session.page.evaluate("() => field().value") == TEXT
        assert await session.page.evaluate("() => document.activeElement.id") == "box"
        _assert_withheld_by(records, "not_read")


@pytest.mark.parametrize("by", BOTH)
async def test_a_text_marked_sensitive_says_so_in_every_record(tmp_path: Path, by: str) -> None:
    page = '<title>f</title><textarea id="t" aria-label="Pick"></textarea>'
    async with browser_env(tmp_path, {"/f": page}) as env:
        session, records = await _typed_into(env, "/f", by, "Pick", "#t", TYPED, sensitive=True)

        assert await session.page.input_value("#t") == TYPED
        _assert_withheld_by(records, "sensitive")


# The kind the hold reads beside a node's attributes, in the same read, as the browser answers for each node: its tag
# (null for a node outside the HTML namespace), its input type as the browser resolves it, whether it is an editing
# host, and whether it matches :read-write. Both holds are the isolated world's: by element_id on the node focused in
# the element, by selector on the node the browser has focused.
def _kind(tag: str | None, input_type: str | None = None, *, editing_host: bool = False, read_write: bool) -> dict:
    return {"tag": tag, "input_type": input_type, "editing_host": editing_host, "read_write": read_write}


KINDS = {
    "an input with no type": ("<input id='t'>", ["#t"], _kind("INPUT", "text", read_write=True)),
    "an input of type `hidden `": ("<input id='t' type='hidden '>", ["#t"], _kind("INPUT", "text", read_write=True)),
    "a read-only input": ("<input id='t' readonly>", ["#t"], _kind("INPUT", "text", read_write=False)),
    "a checkbox": ("<input id='t' type='checkbox'>", ["#t"], _kind("INPUT", "checkbox", read_write=False)),
    "a textarea": ("<textarea id='t'></textarea>", ["#t"], _kind("TEXTAREA", read_write=True)),
    "a select": ("<select id='t'><option>a</option></select>", ["#t"], _kind("SELECT", read_write=False)),
    "a button": ("<button id='t'>b</button>", ["#t"], _kind("BUTTON", read_write=False)),
    "an editing host": (
        "<div id='t' contenteditable='true'>e</div>",
        ["#t"],
        _kind("DIV", editing_host=True, read_write=True),
    ),
    "a plaintext-only editing host": (
        "<div id='t' contenteditable='plaintext-only'>e</div>",
        ["#t"],
        _kind("DIV", editing_host=True, read_write=True),
    ),
    "a block focusable inside an editor": (
        "<div contenteditable='true'><div id='t' tabindex='0'>b</div></div>",
        ["#t"],
        _kind("DIV", read_write=True),
    ),
    "an input inside an editor": (
        "<div contenteditable='true'><input id='t'></div>",
        ["#t"],
        _kind("INPUT", "text", read_write=True),
    ),
    "an svg element": ("<svg id='t' tabindex='0' width='9' height='9'></svg>", ["#t"], _kind(None, read_write=False)),
    "an editor at the top of an open shadow root": (
        "<div id='host'></div><script>host.attachShadow({mode: `open`}).innerHTML ="
        " `<div id=t contenteditable=true>e</div>`;</script>",
        ["#host", "#t"],
        _kind("DIV", editing_host=True, read_write=True),
    ),
}
# The node a path of selectors names: the first in the document, each next one in the open shadow root of the last.
FIND = "(path) => path.slice(1).reduce((at, css) => at.shadowRoot.querySelector(css), document.querySelector(path[0]))"
ISSUE = f"(path, registry) => registry.issue(({FIND})(path))"


@pytest.mark.parametrize("shape", list(KINDS))
async def test_the_hold_reads_its_nodes_kind_beside_its_attributes_by_selector_and_by_element_id(
    tmp_path: Path, shape: str
) -> None:
    page_markup, path, kind = KINDS[shape]
    async with browser_env(tmp_path, {"/f": f"<title>f</title>{page_markup}"}) as env:
        session_id = await env.create("/f")
        page = env.manager.sessions[session_id].page
        await page.evaluate(f"(path) => ({FIND})(path).focus()", path)
        focused = env.manager.element_ids.focused_field(page)
        nonce = secrets.token_hex(16)
        await focused.hold_field(nonce, within_ms=1000)
        by_selector = await focused.release_field(nonce, within_ms=1000)
        element = env.manager.element_ids.element(page, await env.manager.element_ids.evaluate(page, ISSUE, path))
        nonce = secrets.token_hex(16)
        by_element_id = await element.hold_field(nonce)
        await element.release_field(nonce, within_ms=1000)

    for answer in (by_selector, by_element_id):
        assert answer["kind"] == kind, answer
        assert answer["attributes"]["id"] == "t", answer
