"""A field named as a secret by a word other than `password`, in Chromium, through the real BrowserManager.

The type's read of its field and find_elements decided by one rule whether a field was secret, and the raw CDP
passthrough by another, and none of them had `pin`, `cvv` or `cc-csc`: a type into a field so named kept its text as
the action's preview, find_elements gave its value back, and a pierced DOM read held what was typed into it. Each now
asks the one rule (app.pii_secret_fields), which also reads a secret word run together with others (`smsotpcode`,
`2facode`) and in the plural (`client_secrets`), and keeps plain only the whole names it lists (`input_token`,
`secretokenizer` and `tokens` after a word outside ASCII are none). A field is read by the attributes the browser acts
on, each in no namespace. Only the page server is local (test_allowed_hosts_navigation's harness).
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.browser.element_scripts import ELEMENT_ENABLED_SCRIPT
from app.cdp.passthrough import CDPPassthrough
from app.models import BrowserActionDecision
from app.tool_gateway import McpToolGateway
from app.tool_inputs import FindElementsInput
from tests._chromium import requires_chromium
from tests.test_allowed_hosts_navigation import (  # noqa: F401 - _shared_chromium: that module's autouse browser
    _shared_chromium,
    browser_env,
)
from tests.test_secret_field_receipts_chromium import _asked_for, _assert_withheld, _typed_into

pytestmark = [requires_chromium, pytest.mark.asyncio(loop_scope="module")]

TEXT = "4321-typed"
# A field named as a secret by one attribute alone, each labelled for observe by a label that names none: the field,
# that label, and the selector that finds it.
NAMED_SECRET = {
    "aria-label PIN": ('<input id="f" aria-label="PIN">', "PIN", "#f"),
    "name cvv": ('<input id="f" name="cvv" aria-label="Code on the back">', "Code on the back", "#f"),
    "autocomplete cc-csc": ('<input id="f" autocomplete="cc-csc" aria-label="Card check">', "Card check", "#f"),
    # A secret word, or two words that name a secret together, run together with others, and a plural.
    "name smsotpcode": ('<input id="f" name="smsotpcode" aria-label="Code">', "Code", "#f"),
    "name 2facode": ('<input id="f" name="2facode" aria-label="Code">', "Code", "#f"),
    "id loginmfacode": ('<input id="loginmfacode" aria-label="Code">', "Code", "#loginmfacode"),
    "placeholder 2factor code": ('<input id="f" placeholder="2factor code" aria-label="Code">', "Code", "#f"),
    "name hotpcode": ('<input id="f" name="hotpcode" aria-label="Code">', "Code", "#f"),
    "autocomplete one-timecode": ('<input id="f" autocomplete="one-timecode" aria-label="Code">', "Code", "#f"),
    "name client_secrets": ('<input id="f" name="client_secrets" aria-label="Value">', "Value", "#f"),
    "name api_tokens": ('<input id="f" name="api_tokens" aria-label="Value">', "Value", "#f"),
    # A token beside a count word, a listed word with more letters around it, and `tokens` after Cyrillic.
    "name input_token": ('<input id="f" name="input_token" aria-label="Value">', "Value", "#f"),
    "id cachedToken": ('<input id="cachedToken" aria-label="Value">', "Value", "#cachedToken"),
    "name token_input": ('<input id="f" name="token_input" aria-label="Value">', "Value", "#f"),
    "name secretokenizer": ('<input id="f" name="secretokenizer" aria-label="Value">', "Value", "#f"),
    "placeholder Cyrillic, tokens": (
        '<input id="f" placeholder="&#1042;&#1072;&#1096;&#1080; tokens" aria-label="Value">',
        "Value",
        "#f",
    ),
}


@pytest.mark.parametrize("named", list(NAMED_SECRET))
@pytest.mark.parametrize("by", ["selector", "element_id"])
async def test_a_type_into_a_field_named_secret_keeps_no_preview(tmp_path: Path, by: str, named: str) -> None:
    field, label, selector = NAMED_SECRET[named]
    async with browser_env(tmp_path, {"/pay": f"<title>pay</title>{field}"}) as env:
        session, records = await _typed_into(env, "/pay", by, label, selector, TEXT)

        assert await session.page.input_value(selector) == TEXT
        _assert_withheld(records)
        assert TEXT not in json.dumps(records[:-1])


# The same three fields filled in, beside a plain one; their ids name nothing.
FILLED = (
    "<title>pay</title>"
    '<input id="a" aria-label="PIN"><input id="b" name="cvv"><input id="c" autocomplete="cc-csc">'
    '<input id="d" name="city" aria-label="City">'
)
FILLED_IN = {"a": "1111-pin", "b": "2222-cvv", "c": "3333-csc", "d": "Springfield"}


async def _filled(env) -> object:
    session_id = await env.create("/pay")
    session = env.manager.sessions[session_id]
    for element_id, value in FILLED_IN.items():
        await session.page.fill(f"#{element_id}", value)
    return session_id, session


async def test_find_elements_withholds_a_pin_fields_value(tmp_path: Path) -> None:
    async with browser_env(tmp_path, {"/pay": FILLED}) as env:
        session_id, _ = await _filled(env)
        env.manager.ensure_session_accessible = AsyncMock(return_value=None)
        gateway = McpToolGateway(manager=env.manager, orchestrator=SimpleNamespace(), job_queue=SimpleNamespace())

        found = await gateway._find_elements(FindElementsInput(session_id=session_id, selector="input"))

        values = {element["id"]: (element["value"], element.get("value_redacted")) for element in found["elements"]}
        assert values == {"a": (None, True), "b": (None, True), "c": (None, True), "d": ("Springfield", None)}


async def test_dom_get_document_blanks_a_pin_fields_value(tmp_path: Path) -> None:
    async with browser_env(tmp_path, {"/pay": FILLED}) as env:
        _, session = await _filled(env)
        cdp = await CDPPassthrough.from_page(session.page)

        read = json.dumps(await cdp.raw_cdp_command("DOM.getDocument", {"depth": -1, "pierce": True}))

        for secret in ("1111-pin", "2222-cvv", "3333-csc"):
            assert secret not in read
        assert "Springfield" in read


# A page can put an attribute of the name a field's own has in a namespace of its own, before the field's own
# (setAttributeNS): getAttribute answers the first attribute of that name, so to the type's read, find_elements and the
# approval the password field below was a text field and the field named `password` one named `city`, where the raw
# CDP read, which reads every attribute, blanked it.
NAMESPACED_FIRST = {
    "type": "el.setAttributeNS('urn:x', 'type', 'text'); el.setAttributeNS(null, 'type', 'password');",
    "name": "el.setAttributeNS('urn:x', 'name', 'city'); el.setAttributeNS(null, 'name', 'password');",
}


def _namespaced_first(attribute: str) -> str:
    return (
        '<title>pay</title><input id="f" aria-label="Value">'
        f"<script>const el = document.getElementById('f'); {NAMESPACED_FIRST[attribute]}</script>"
    )


@pytest.mark.parametrize("attribute", list(NAMESPACED_FIRST))
@pytest.mark.parametrize("by", ["selector", "element_id"])
async def test_a_field_is_read_by_the_attributes_the_browser_acts_on(tmp_path: Path, by: str, attribute: str) -> None:
    async with browser_env(tmp_path, {"/pay": _namespaced_first(attribute)}) as env:
        session, records = await _typed_into(env, "/pay", by, "Value", "#f", TEXT)
        session_id = next(key for key, value in env.manager.sessions.items() if value is session)
        env.manager.ensure_session_accessible = AsyncMock(return_value=None)
        gateway = McpToolGateway(manager=env.manager, orchestrator=SimpleNamespace(), job_queue=SimpleNamespace())
        named = {"selector": "#f"}
        if by == "element_id":
            items = (await env.manager.observe(session_id, preset="text"))["interactables"]
            (field,) = [item for item in items if item.get("label") == "Value"]
            named = {"element_id": field["element_id"]}
        change = BrowserActionDecision(action="type", reason="r", text="again", risk_category="post", **named)

        found = await gateway._find_elements(FindElementsInput(session_id=session_id, selector="#f"))
        approval = await _asked_for(env, session_id, change)

        # The browser's own reads: a password field, or one named `password`.
        held = await session.page.eval_on_selector("#f", "(el) => [el.type, el.name]")
        assert held == (["password", ""] if attribute == "type" else ["text", "password"])
        (element,) = found["elements"]
        withheld = {
            "the type's preview": TEXT not in json.dumps(records[:-1]),
            "find_elements' value": (element["value"], element.get("value_redacted")) == (None, True),
            "the approval's read": approval["field_read"] == "secret",
        }
        assert withheld == dict.fromkeys(withheld, True)
        _assert_withheld(records)


# observe names an input by its value only where its type is a button's, and reads its role and the forms outline's
# type by the same attribute: a `type` of submit in a namespace of its own before a password field's own made observe
# name the field by the password typed into it, a button by its role, and a submit button in the outline.
NAMESPACED_SUBMIT_FIRST = (
    '<title>pay</title><form><input id="f" placeholder="Value"></form>'
    "<script>const el = document.getElementById('f'); el.setAttributeNS('urn:x', 'type', 'submit');"
    " el.setAttributeNS(null, 'type', 'password');</script>"
)


@pytest.mark.parametrize("by", ["selector", "element_id"])
async def test_observe_reads_a_field_by_the_attributes_the_browser_acts_on(tmp_path: Path, by: str) -> None:
    async with browser_env(tmp_path, {"/pay": NAMESPACED_SUBMIT_FIRST}) as env:
        session, records = await _typed_into(env, "/pay", by, "Value", "#f", TEXT)
        session_id = next(key for key, value in env.manager.sessions.items() if value is session)

        observed = await env.manager.observe(session_id, preset="normal")

        assert await session.page.eval_on_selector("#f", "(el) => el.type") == "password"
        (field,) = [item for item in observed["interactables"] if item["tag"] == "input"]
        ((outlined,),) = [form["fields"] for form in observed["dom_outline"]["forms"]]
        seen = {
            "observe holds the text": TEXT in json.dumps(observed, default=str),
            "label": field["label"],
            "role": field["role"],
            "type": field["type"],
            "the outline's type": outlined["type"],
            "the outline's label": outlined["label"],
        }
        assert seen == {
            "observe holds the text": False,
            "label": "Value",
            "role": "textbox",
            "type": "password",
            "the outline's type": "password",
            "the outline's label": "Value",
        }
        _assert_withheld(records)


# observe names an element, and reads its role and its state, by every attribute in no namespace, the one the browser
# acts on: one in a namespace of its own, alone or before the element's own, is none to the browser. Each case: the
# markup, the element the page sets the attribute on, the attribute, its namespaced value and its own (None: none),
# and what observe reads of the element as the browser has it. An aria-labelledby only in a namespace named the field
# by the hidden text of the element it pointed at.
NAMESPACED_NAMING = {
    "aria-labelledby": (
        '<input id="f" placeholder="Value"><div id="t" hidden>decoy-text</div>',
        "#f",
        ("aria-labelledby", "t", None),
        {"label": "Value"},
    ),
    "title": ('<input id="f">', "#f", ("title", "decoy-title", "Own title"), {"label": "Own title"}),
    "alt of an image input": (
        '<input id="f" type="image" style="width: 40px; height: 20px">',
        "#f",
        ("alt", "decoy-alt", "Own alt"),
        {"label": "Own alt"},
    ),
    "alt of an image in a link": (
        '<a href="/x"><img id="i" style="width: 20px; height: 20px"></a>',
        "#i",
        ("alt", "decoy-alt", "Own alt"),
        {"label": "Own alt"},
    ),
    "href, as a link's name": (
        '<a style="display: inline-block; width: 20px; height: 20px"></a>',
        "a",
        ("href", "/decoy", "/own"),
        {"label": "/own"},
    ),
    "href, as a link's role": ("<a>Plain</a>", "a", ("href", "/decoy", None), {"role": "generic"}),
    "aria-checked": (
        '<input id="f" type="checkbox" aria-label="Agree">',
        "#f",
        ("aria-checked", "true", None),
        {"checked": False},
    ),
}


def _namespaced_naming(case: str) -> str:
    markup, at, (attribute, namespaced, own), _ = NAMESPACED_NAMING[case]
    script = f"const el = document.querySelector('{at}'); el.setAttributeNS('urn:x', '{attribute}', '{namespaced}');"
    if own is not None:
        script += f" el.setAttributeNS(null, '{attribute}', '{own}');"
    return f"<title>page</title>{markup}<script>{script}</script>"


@pytest.mark.parametrize("case", list(NAMESPACED_NAMING))
async def test_observe_names_an_element_by_the_attributes_the_browser_acts_on(tmp_path: Path, case: str) -> None:
    async with browser_env(tmp_path, {"/page": _namespaced_naming(case)}) as env:
        session_id = await env.create("/page")

        observed = await env.manager.observe(session_id, preset="normal")

        (item,) = [item for item in observed["interactables"] if item["tag"] in ("input", "a")]
        expected = NAMESPACED_NAMING[case][3]
        assert {name: item[name] for name in expected} == expected
        assert "decoy" not in json.dumps(observed["interactables"])


# What observe reads of an element besides its name, and what it names it by beside round 6's cases, each by a
# namespaced attribute alone and before the element's own: each case, the markup, the element the page sets the
# attribute on, the attribute, its namespaced value and its own (None: none), the tag of the element observe lists,
# and what it reads of it.
NAMESPACED_READS = {
    "aria-label first": ('<input id="f">', "#f", ("aria-label", "decoy-label", "Own label"), "input", {"label": "Own label"}),
    "aria-label alone": ('<input id="f" placeholder="Value">', "#f", ("aria-label", "decoy-label", None), "input", {"label": "Value"}),
    "placeholder first": ('<input id="f">', "#f", ("placeholder", "decoy-ph", "Own placeholder"), "input", {"label": "Own placeholder"}),
    "placeholder alone": ('<input id="f" name="own-name">', "#f", ("placeholder", "decoy-ph", None), "input", {"label": "own-name"}),
    "name first": ('<input id="f">', "#f", ("name", "decoy-name", "own-name"), "input", {"label": "own-name"}),
    "name alone": ('<input id="f">', "#f", ("name", "decoy-name", None), "input", {"label": "f"}),
    "aria-disabled first": ('<button id="b">Go</button>', "#b", ("aria-disabled", "true", "false"), "button", {"disabled": False}),
    "aria-disabled alone": ('<button id="b">Go</button>', "#b", ("aria-disabled", "true", None), "button", {"disabled": False}),
    "aria-pressed first": ('<button id="b">Go</button>', "#b", ("aria-pressed", "true", "false"), "button", {"checked": False}),
    "aria-pressed alone": ('<button id="b">Go</button>', "#b", ("aria-pressed", "true", None), "button", {"checked": None}),
    "aria-selected first": ('<div id="t" role="tab">Tab</div>', "#t", ("aria-selected", "true", "false"), "div", {"checked": False}),
    "aria-selected alone": ('<div id="t" role="tab">Tab</div>', "#t", ("aria-selected", "true", None), "div", {"checked": None}),
}  # fmt: skip


def _namespaced(markup: str, at: str, attribute: str, namespaced: str, own: str | None) -> str:
    script = f"const el = document.querySelector('{at}'); el.setAttributeNS('urn:x', '{attribute}', '{namespaced}');"
    if own is not None:
        script += f" el.setAttributeNS(null, '{attribute}', '{own}');"
    return f"<title>page</title>{markup}<script>{script}</script>"


@pytest.mark.parametrize("case", list(NAMESPACED_READS))
async def test_observe_reads_an_elements_state_by_the_attributes_the_browser_acts_on(tmp_path: Path, case: str) -> None:
    markup, at, (attribute, namespaced, own), tag, expected = NAMESPACED_READS[case]
    async with browser_env(tmp_path, {"/page": _namespaced(markup, at, attribute, namespaced, own)}) as env:
        session_id = await env.create("/page")

        observed = await env.manager.observe(session_id, preset="normal")

        (item,) = [item for item in observed["interactables"] if item["tag"] == tag]
        assert {name: item[name] for name in expected} == expected
        assert "decoy" not in json.dumps(observed["interactables"])


# The forms outline reads a form's action and method, and a field's aria-disabled, as the browser acts on them: a
# namespaced one alone is none, and one before the form's own is not the form's.
NAMESPACED_FORM = {
    "first": (
        "form.setAttributeNS('urn:x', 'action', '/decoy-action'); form.setAttributeNS(null, 'action', '/own-action');"
        " form.setAttributeNS('urn:x', 'method', 'decoy'); form.setAttributeNS(null, 'method', 'post');"
        " button.setAttributeNS('urn:x', 'aria-disabled', 'true'); button.setAttributeNS(null, 'aria-disabled', 'false');",
        {"action": "/own-action", "method": "post", "disabled": False},
    ),
    "alone": (
        "form.setAttributeNS('urn:x', 'action', '/decoy-action'); form.setAttributeNS('urn:x', 'method', 'decoy');"
        " button.setAttributeNS('urn:x', 'aria-disabled', 'true');",
        {"action": None, "method": "get", "disabled": False},
    ),
}


@pytest.mark.parametrize("case", list(NAMESPACED_FORM))
async def test_the_forms_outline_reads_a_form_by_the_attributes_the_browser_acts_on(tmp_path: Path, case: str) -> None:
    script, expected = NAMESPACED_FORM[case]
    page = (
        '<title>page</title><form id="f"><input name="q" placeholder="Search"><button id="b">Go</button></form>'
        "<script>const form = document.getElementById('f'); const button = document.getElementById('b');"
        f" {script}</script>"
    )
    async with browser_env(tmp_path, {"/page": page}) as env:
        session_id = await env.create("/page")
        session = await env.manager.get_session(session_id)
        browser_method = await session.page.eval_on_selector("#f", "(form) => form.method")

        observed = await env.manager.observe(session_id, preset="normal")

        (form,) = observed["dom_outline"]["forms"]
        (button,) = [field for field in form["fields"] if field["tag"] == "button"]
        seen = {"action": form["action"], "method": form["method"], "disabled": button["disabled"]}
        assert seen == expected
        assert browser_method == expected["method"]


# The enabled check reads an element as Playwright's own check does, by getAttribute and hasAttribute, which take an
# attribute of the name in a namespace of its own: a link whose only href is namespaced is a link to both, so its
# aria-disabled makes it disabled, and so is a button whose only disabled, or aria-disabled, is namespaced. The
# controller's wait waits on what Playwright's waits on.
ENABLED_AS_PLAYWRIGHT = {
    "a link's href": ("<a id='e' aria-disabled='true'>Delete</a>", "href", "/x"),
    "a presentational link's href": ("<a id='e' role='none' aria-disabled='true'>Delete</a>", "href", "/x"),
    "a button's disabled": ("<button id='e'>Delete</button>", "disabled", ""),
    "a button's aria-disabled": ("<button id='e'>Delete</button>", "aria-disabled", "true"),
    # Playwright reads an element's role by getAttribute: a namespaced role of button makes aria-disabled count.
    "a div's role": ("<div id='e' aria-disabled='true'>Delete</div>", "role", "button"),
}


@pytest.mark.parametrize("case", list(ENABLED_AS_PLAYWRIGHT))
async def test_the_enabled_check_reads_an_element_as_playwrights_does(tmp_path: Path, case: str) -> None:
    markup, attribute, value = ENABLED_AS_PLAYWRIGHT[case]
    script = f"<script>document.getElementById('e').setAttributeNS('urn:x', '{attribute}', '{value}');</script>"
    async with browser_env(tmp_path, {"/page": f"<title>page</title>{markup}{script}"}) as env:
        session_id = await env.create("/page")
        page = (await env.manager.get_session(session_id)).page
        handle = await page.query_selector("#e")

        playwright_enabled = await page.locator("#e").is_enabled()
        controller_enabled = await handle.evaluate(ELEMENT_ENABLED_SCRIPT)

        assert (playwright_enabled, controller_enabled) == (False, False)


async def test_a_selectors_attribute_match_with_no_namespace_reads_the_attribute_in_none(tmp_path: Path) -> None:
    # What the page-script scan allows: `[role=button]` and `a[href]` match the attribute in no namespace, the one the
    # shared read reads, and `*|` one in any.
    page = (
        "<title>page</title><a id='ns'>A</a><a id='own' href='/own' role='button'>B</a><script>"
        "const el = document.getElementById('ns'); el.setAttributeNS('urn:x', 'href', '/x');"
        " el.setAttributeNS('urn:x', 'role', 'button');</script>"
    )
    async with browser_env(tmp_path, {"/page": page}) as env:
        session_id = await env.create("/page")
        session = await env.manager.get_session(session_id)

        matches = await session.page.evaluate(
            "() => Object.fromEntries(['ns', 'own'].map((id) => { const el = document.getElementById(id);"
            " return [id, ['a[href]', '[role=button]', '[*|href]', '[*|role=button]'].map((css) => el.matches(css))]; }))"
        )

        assert matches == {"ns": [False, False, True, True], "own": [True, True, True, True]}
