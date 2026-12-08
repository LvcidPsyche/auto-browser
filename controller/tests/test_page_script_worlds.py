"""Tests of tests/_page_script_worlds.py: SITES against the source under app/, and the reader on small trees."""

from __future__ import annotations

import textwrap
from html.parser import HTMLParser
from pathlib import Path

import pytest

from app.browser import prefetch
from app.routes import system
from tests import _page_script_worlds as worlds
from tests._page_script_worlds import ANY_SCRIPT, PLAYWRIGHTS_OWN, Site

# The PAGES_WORLD_ELEMENT calls and pinned scripts in SITES, counted.
PAGES_WORLD_ELEMENT_CALLS = 15
PAGES_WORLD_ELEMENT_SCRIPTS = 12


def test_the_found_uses_are_listed() -> None:
    uses, _ = worlds.found()
    unlisted, _ = worlds.audit(uses, worlds.SITES)

    assert not unlisted, (
        f"app/ can run script in a browser at a place SITES does not list. {worlds.ADVICE}:\n  " + "\n  ".join(unlisted)
    )


def test_the_listed_uses_are_found() -> None:
    uses, _ = worlds.found()
    _, stale = worlds.audit(uses, worlds.SITES)

    assert not stale, "SITES lists a use the source does not hold as listed:\n  " + "\n  ".join(stale)


def test_the_entries_are_distinct_and_give_a_reason() -> None:
    keys = [(site.path, site.function, site.use, site.script) for site in worlds.SITES]

    assert len(set(keys)) == len(keys)
    for site in worlds.SITES:
        assert site.why.strip() and site.count >= 1, site


def test_the_pins_match_the_digests_of_their_texts() -> None:
    changed = [
        f"app/{site.path} in {site.function}: {site.use}({site.script}): its text digests to {read}, not {site.pin}"
        for site in worlds.SITES
        if site.pin not in (None, ANY_SCRIPT, PLAYWRIGHTS_OWN)
        and (read := worlds.digest(worlds.text_of(site))) != site.pin
    ]

    assert not changed, "the text of a listed script is not the one SITES pins:\n  " + "\n  ".join(changed)


def test_the_source_pins_match_the_source_digests() -> None:
    any_script = {(site.path, site.function) for site in worlds.SITES if site.pin == ANY_SCRIPT}
    changed = [
        f"app/{path} in {function}: its source digests to {read}, not {pin}"
        for (path, function), pin in worlds.SOURCES.items()
        if (read := worlds.source_digest(path, function)) != pin
    ]

    assert any_script <= worlds.SOURCES.keys()
    assert not changed, "the source of a function that puts a script together is not the one SOURCES pins:\n  " + (
        "\n  ".join(changed)
    )


def test_the_element_reads_in_the_pages_world_are_counted() -> None:
    reads = [site for site in worlds.SITES if site.world == worlds.PAGES_WORLD_ELEMENT]
    calls = sum(site.count for site in reads if site.use.rpartition(".")[2] in worlds.SCRIPT_CALLS)
    pins = {site.pin for site in reads} - {None, PLAYWRIGHTS_OWN}

    assert ANY_SCRIPT not in pins
    assert (calls, len(pins)) == (PAGES_WORLD_ELEMENT_CALLS, PAGES_WORLD_ELEMENT_SCRIPTS)


def test_allowed_returns_the_table_pins_of_a_function() -> None:
    expressions = {
        ("Runtime.evaluate", worlds.digest(text)) for text in (prefetch._READY, prefetch._GET, prefetch._SET)
    }

    # A carrier takes its callers' pins; the callers' function gets none.
    assert worlds.allowed("browser/prefetch.py", "_set_pref.evaluate") == expressions
    assert worlds.allowed("browser/prefetch.py", "_set_pref") == frozenset()
    assert worlds.allowed("routes/system.py", "_render_fixture") == {
        ("setContent", worlds.digest(system._DEEP_HEALTH_HTML))
    }
    assert worlds.allowed("routes/system.py", "run_deep_health_probe") == frozenset()
    # An ANY_SCRIPT entry's pin.
    assert worlds.allowed("tool_gateway/gateway.py", "McpToolGateway._eval_js") == {("evaluateExpression", ANY_SCRIPT)}


class _Markup(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.elements: set[str] = set()
        self.attributes: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.elements.add(tag)
        self.attributes |= {name for name, _ in attrs}


def test_the_deep_health_markup_parses_to_the_expected_tags_and_attributes() -> None:
    markup = _Markup()
    markup.feed(system._DEEP_HEALTH_HTML)

    assert markup.elements == {"html", "head", "meta", "title", "body", "main"}
    assert markup.attributes == {"lang", "charset", "data-ab-deep-health"}


Uses = tuple[list[worlds.Found], dict[worlds.Found, list[worlds.Found]]]


def _uses(tmp_path: Path, source: str, any_script: frozenset[str] = frozenset(), **more: str) -> Uses:
    for name, text in {"added": source, **more}.items():
        (tmp_path / f"{name}.py").write_text(textwrap.dedent(text), encoding="utf-8")
    return worlds.read(tmp_path, any_script=any_script)


def _unlisted(tmp_path: Path, source: str, *sites: Site, **more: str) -> list[str]:
    return worlds.audit(_uses(tmp_path, source, **more)[0], list(sites))[0]


# Statements of a function `act`, and the use the reader reports for them.
WRITTEN = {
    "a call": ("await locator.evaluate('() => 1')", "locator.evaluate('() => 1')"),
    "a call that names its script by keyword": (
        "await page.evaluate(expression=SCRIPT, arg=1)",
        "page.evaluate(SCRIPT)",
    ),
    "a call whose script comes second": (
        "await page.eval_on_selector_all('a', '(links) => links.length')",
        "page.eval_on_selector_all('(links) => links.length')",
    ),
    "a call kept under another name": ("run = locator.evaluate\nawait run('() => 1')", "locator.evaluate"),
    "a call looked up by its name": ("await getattr(locator, 'evaluate')('() => 1')", '"evaluate"'),
    "a bare name": ("from elsewhere import evaluate\nawait evaluate('() => 1', page)", "evaluate('() => 1')"),
    "a call taken out by a match": (
        "match locator:\n    case object(evaluate=run):\n        await run('() => 1')",
        "case object(evaluate=)",
    ),
    "a DevTools method": ("await session.send('Runtime.evaluate', {'expression': '1'})", '"Runtime.evaluate"'),
    "an init script": ("await context.add_init_script(READY)", "context.add_init_script(READY)"),
    "a script element added by Playwright": ("await page.add_script_tag(content=READY)", "page.add_script_tag(READY)"),
    "markup written into a page": ("await page.set_content(MARKUP)", "page.set_content(MARKUP)"),
    "a script element in markup": ("MARKUP = '<main>ready</main><SCRIPT>window.ready = true</SCRIPT>'", '"<SCRIPT"'),
    "a script element in bytes": ("MARKUP = b'<main>ready</main><script>window.ready = true</script>'", '"<script"'),
    "a script element in strings joined by +": ("MARKUP = '<scr' + 'ipt>' + READY + '</scr' + 'ipt>'", '"<script"'),
    "a script element made by a script": (
        """ADD = "document.head.append(document.createElement('script'))" """,
        '"createElement(\'script"',
    ),
    "a script element made by a script, with its namespace": (
        """ADD = "document.head.append(document.createElementNS(XHTML, 'script'))" """,
        '"createElementNS(XHTML, \'script"',
    ),
    "a script element made by a script, with its namespace from a call": (
        """ADD = "document.head.append(document.createElementNS(ns(), 'script'))" """,
        '"createElementNS(ns(), \'script"',
    ),
    "a handler attribute in markup": ("""MARKUP = '<button onclick="go()">go</button>'""", '"<button onclick="'),
    "a handler attribute after a slash": ("MARKUP = '<svg/onload=go()>'", '"<svg/onload="'),
    "a handler attribute set by a script": (
        """WRITE = "el.setAttribute('onclick', 'go()')" """,
        "\"setAttribute('onclick'\"",
    ),
    "markup written by a script beside an element": (
        """WRITE = "el.insertAdjacentHTML('afterend', MARKUP)" """,
        '"insertAdjacentHTML"',
    ),
    "markup a script sets in an element": ('WRITE = "el.innerHTML = MARKUP"', '".innerHTML ="'),
    "markup a script sets for an element": ('WRITE = "el.outerHTML += MARKUP"', '".outerHTML +="'),
    "markup a script writes into its document": ('WRITE = "document.write(MARKUP)"', '"document.write"'),
    "markup a script sets without a sanitizer": ('WRITE = "el.setHTMLUnsafe(MARKUP)"', '"setHTMLUnsafe"'),
    "markup a script parses without a sanitizer": ('WRITE = "Document.parseHTMLUnsafe(MARKUP)"', '"parseHTMLUnsafe"'),
    "markup a script parses into a fragment": (
        'WRITE = "range.createContextualFragment(MARKUP)"',
        '"createContextualFragment"',
    ),
    "a script in an address": ("URL = 'javascript:void(0)'", '"javascript:"'),
    "markup in an address": ("URL = 'data:text/html,<b>ready</b>'", '"data:text/html"'),
    "an image that can hold a script, in an address": ("URL = 'data:image/svg+xml,<svg/>'", '"data:image/svg+xml"'),
    "a function bound into a page": ("await page.expose_function('report', print)", "page.expose_function('report')"),
    "a selector engine registered": (
        "await playwright.selectors.register('mine', script=ENGINE)",
        "playwright.selectors",
    ),
    "a selector engine that runs in the page's world": ("page.locator('_react=Button')", '"_react="'),
    "a selector engine named with a space": ("page.locator('_vue =Button')", '"_vue ="'),
    "a new context of pages": ("await browser.new_context()", "browser.new_context"),
    "a new page, and so a context of its own on a browser": ("await browser.new_page()", "browser.new_page"),
    "a context option that Playwright applies with a script": (
        "await browser.new_context(service_workers='block')",
        "service_workers=",
    ),
    "a call that runs an expression of Playwright's own": (
        "await locator.all_inner_texts()",
        "locator.all_inner_texts()",
    ),
    "an event Playwright dispatches": ("await locator.dispatch_event('click')", "locator.dispatch_event('click')"),
    "a style element added by Playwright": ("await page.add_style_tag(content=STYLE)", "page.add_style_tag(STYLE)"),
    "markup served into a page": (
        "await route.fulfill(content_type='text/html', body=MARKUP)",
        "route.fulfill(MARKUP)",
    ),
    "recorded responses served into a page": ("await page.route_from_har(RECORDED)", "page.route_from_har(RECORDED)"),
    "a web socket answered for a page": ("await page.route_web_socket(SOCKET, print)", "page.route_web_socket(SOCKET)"),
    "a clock of Playwright's own": ("await page.clock.install()", "page.clock"),
    "the frame of an element's handle": ("await handle.owner_frame()", "handle.owner_frame"),
    "files handed to an element's handle": ("await handle.set_input_files(PATH)", "handle.set_input_files"),
    "a trace, whose snapshots a script of Playwright's takes": (
        "await context.tracing.start(snapshots=True)",
        "context.tracing",
    ),
}


@pytest.mark.parametrize("written", WRITTEN)
def test_a_use_the_table_lacks_is_reported(tmp_path: Path, written: str) -> None:
    statements, use = WRITTEN[written]
    source = "async def act(page, locator, session, context, route, browser, playwright):\n"

    unlisted = _unlisted(tmp_path, source + textwrap.indent(statements, "    "))

    assert [line for line in unlisted if line.endswith(f" in act: {use}")], unlisted


def test_a_devtools_reload_that_names_no_script_is_no_use(tmp_path: Path) -> None:
    source = """
    async def again(session):
        await session.send("Page.reload", {"ignoreCache": True})
    """

    assert _unlisted(tmp_path, source) == []


def test_a_function_of_a_listed_name_is_read_by_its_uses(tmp_path: Path) -> None:
    """The definition is no use; the call in it and the call of it are."""
    source = """
    class Reader:
        async def evaluate(self, script):
            return await self.page.evaluate(script)

    async def read(reader):
        return await reader.evaluate("() => 1")
    """

    assert _unlisted(tmp_path, source) == [
        "app/added.py:4 in Reader.evaluate: self.page.evaluate(script)",
        "app/added.py:7 in read: reader.evaluate('() => 1')",
    ]


def test_a_default_or_a_decorator_is_read_in_the_scope_around_its_function(tmp_path: Path) -> None:
    """Python evaluates them where the function is defined."""
    source = """
    class Reader:
        @staticmethod
        @registered(page.evaluate("() => 1"))
        async def read(value=page.evaluate("() => 2"), *, other=page.evaluate("() => 3")):
            return await page.evaluate("() => 4")
    """

    assert _unlisted(tmp_path, source) == [
        "app/added.py:4 in Reader: page.evaluate('() => 1')",
        "app/added.py:5 in Reader: page.evaluate('() => 2')",
        "app/added.py:5 in Reader: page.evaluate('() => 3')",
        "app/added.py:6 in Reader.read: page.evaluate('() => 4')",
    ]


def test_an_expression_nested_past_pythons_own_depth_is_read(tmp_path: Path) -> None:
    source = "TOTAL = " + " + ".join(["1"] * 1500) + '\nMARKUP = "<script>"\n'

    assert _unlisted(tmp_path, source) == ['app/added.py:2 in <module>: "<script"']


def test_a_script_handed_through_two_functions_or_a_method_is_followed_to_where_it_is_named(tmp_path: Path) -> None:
    source = """
    class Reader:
        async def _run(self, locator, script):
            return await locator.evaluate(script)

        async def _read(self, script, locator):
            return await self._run(locator, script)

        async def title(self, locator):
            return await self._read("() => document.title", locator)

        @staticmethod
        async def heading(script, locator):
            return await locator.evaluate(script)
    """
    other = """
    async def elsewhere(reader, locator):
        await Reader.heading("() => document.querySelector('h1')", locator)
        return await reader._read("() => 2", locator)
    """

    uses, _ = _uses(tmp_path, source, other=other)

    assert [str(use) for use in uses] == [
        "app/added.py:4 in Reader._run: locator.evaluate(script)",
        "app/added.py:7 in Reader._read: self._run(script)",
        "app/added.py:10 in Reader.title: self._read('() => document.title')",
        "app/added.py:14 in Reader.heading: locator.evaluate(script)",
        "app/other.py:3 in elsewhere: Reader.heading(\"() => document.querySelector('h1')\")",
        "app/other.py:4 in elsewhere: reader._read('() => 2')",
    ]


def test_a_script_kept_under_a_local_name_is_followed_to_where_it_is_named(tmp_path: Path) -> None:
    source = """
    async def read(page, expression):
        script = expression
        return await page.evaluate(script)

    async def title(page):
        return await read(page, "() => document.title")
    """

    assert [str(use) for use in _uses(tmp_path, source)[0]] == [
        "app/added.py:4 in read: page.evaluate(script)",
        "app/added.py:7 in title: read('() => document.title')",
    ]


SENT_ON = """
async def set_pref(session):
    async def evaluate(expression):
        message = {"method": "Runtime.evaluate", "params": {"expression": expression}}
        return await session.send("Target.sendMessageToTarget", {"message": message})

    await evaluate(READY)
    return await evaluate(expression=GET)

async def elsewhere(locator):
    return await locator.evaluate(OTHER)
"""
WHY = "reads the element; runs in the page's world; listed"


def test_a_function_that_hands_a_script_on_may_send_what_its_own_callers_name(tmp_path: Path) -> None:
    uses, callers = _uses(tmp_path, SENT_ON)
    sites = [
        Site("added.py", "set_pref.evaluate", '"Runtime.evaluate"', worlds.OWN_PAGE, WHY),
        Site("added.py", "set_pref", "evaluate", worlds.OWN_PAGE, WHY, script="READY", pin="1" * 12),
        Site("added.py", "set_pref", "evaluate", worlds.OWN_PAGE, WHY, script="GET", pin="2" * 12),
        Site(
            "added.py", "elsewhere", "locator.evaluate", worlds.PAGES_WORLD_ELEMENT, WHY, script="OTHER", pin="3" * 12
        ),
    ]

    assert worlds.audit(uses, sites) == ([], [])
    assert worlds.allowances(uses, callers, sites) == {
        ("added.py", "set_pref.evaluate"): {("Runtime.evaluate", "1" * 12), ("Runtime.evaluate", "2" * 12)},
        ("added.py", "elsewhere"): {("evaluateExpression", "3" * 12)},
    }


def test_a_function_inside_another_named_in_a_string_there_is_a_use(tmp_path: Path) -> None:
    source = """
    async def set_pref(session):
        async def send_on(expression):
            return await session.send("Runtime.evaluate", {"expression": expression})

        await locals()["send_on"](READY)

    def elsewhere(names):
        return names["send_on"]
    """
    uses = [str(use) for use in _uses(tmp_path, source)[0]]

    assert 'app/added.py:6 in set_pref: "send_on"' in uses
    assert not [use for use in uses if " in elsewhere: " in use]


def test_allowances_depend_on_the_class_of_an_entry(tmp_path: Path) -> None:
    source = """
    async def ended(handle, script):
        return await handle.evaluate(script)

    async def stop(handle):
        await ended(handle, STOP)
        return await handle.evaluate(SCRIPT)
    """
    uses, callers = _uses(tmp_path, source)

    for world in (worlds.CONTROLLERS_WORLD, worlds.NO_BROWSER, worlds.SESSION_PAGES, *worlds.SENDING):
        sites = [
            Site("added.py", "ended", "handle.evaluate", worlds.PAGES_WORLD_ELEMENT, WHY, script="script"),
            Site("added.py", "stop", "ended", world, WHY, script="STOP", pin="1" * 12),
            Site("added.py", "stop", "handle.evaluate", world, WHY, script="SCRIPT", pin=ANY_SCRIPT),
        ]
        sends = {
            ("added.py", "ended"): {("evaluateExpression", "1" * 12)},
            ("added.py", "stop"): {("evaluateExpression", ANY_SCRIPT)},
        }
        assert worlds.allowances(uses, callers, sites) == (sends if world in worlds.SENDING else {}), world


def test_the_reader_reads_references_to_the_functions_it_is_given(tmp_path: Path) -> None:
    source = """
    class Gateway:
        async def _eval_js(self, payload):
            return await self.page.evaluate(payload.expression)
    """
    other = """
    def register(registry, gateway):
        registry.add(handler=gateway._eval_js)
        registry.add(handler=getattr(gateway, "_eval_js"))

    async def run(gateway, payload):
        return await gateway._eval_js(payload)
    """
    inside = "app/added.py:4 in Gateway._eval_js: self.page.evaluate(payload.expression)"

    assert [str(use) for use in _uses(tmp_path, source, other=other)[0]] == [inside]
    assert [str(use) for use in _uses(tmp_path, source, frozenset({"_eval_js"}), other=other)[0]] == [
        inside,
        "app/other.py:3 in register: gateway._eval_js",
        'app/other.py:4 in register: "_eval_js"',
        "app/other.py:7 in run: gateway._eval_js",
    ]


def test_a_carrier_or_a_call_renamed_as_it_is_imported_or_looked_up_by_its_name_is_a_use(tmp_path: Path) -> None:
    source = """
    async def ended(handle, script):
        return await handle.evaluate(script)
    """
    other = """
    import sys
    from added import ended as end
    from elsewhere import evaluate as run, describe as told

    async def stop(handle, page):
        await end(handle, "(seen) => seen.stop()")
        await run(page, "() => 1")
        await getattr(sys.modules["added"], "ended")(handle, "(seen) => seen.stop()")
    """

    uses = [str(use) for use in _uses(tmp_path, source, other=other)[0]]

    assert uses == [
        "app/added.py:3 in ended: handle.evaluate(script)",
        "app/other.py:3 in <module>: ended as end",
        "app/other.py:4 in <module>: evaluate as run",
        'app/other.py:9 in stop: "ended"',
    ]


def test_a_call_that_is_not_followed_makes_no_carrier(tmp_path: Path) -> None:
    source = """
    async def read(element_ids, page):
        return await element_ids.evaluate(page, SCRIPT)

    async def twice(element_ids, page):
        return await read(element_ids, page)
    """
    (tmp_path / "added.py").write_text(textwrap.dedent(source), encoding="utf-8")

    followed, callers = worlds.read(tmp_path)
    left, none = worlds.read(tmp_path, frozenset({("added.py", "read", "element_ids.evaluate")}))

    assert callers and "app/added.py:6 in twice: read(page)" in [str(use) for use in followed]
    assert not none and [str(use) for use in left] == ["app/added.py:3 in read: element_ids.evaluate(page)"]


TWO_SCRIPTS = """
async def read(locator):
    first = await locator.evaluate(FIRST)
    return first, await locator.evaluate(SECOND)
"""


def test_an_entry_without_a_script_holds_the_other_uses_of_its_spelling(tmp_path: Path) -> None:
    first = Site("added.py", "read", "locator.evaluate", worlds.PAGES_WORLD_ELEMENT, WHY, script="FIRST")
    others = Site("added.py", "read", "locator.evaluate", worlds.CONTROLLERS_WORLD, WHY)
    uses, _ = _uses(tmp_path, TWO_SCRIPTS)

    assert worlds.audit(uses, [first, others]) == ([], [])
    # Without the first entry, the other holds both calls, and is listed for one.
    assert worlds.audit(uses, [others]) == ([], ["app/added.py in read: locator.evaluate: listed 1, found 2"])


def test_an_entry_whose_use_is_gone_is_reported(tmp_path: Path) -> None:
    gone = Site("added.py", "read", "locator.evaluate", worlds.PAGES_WORLD_ELEMENT, WHY, script="THIRD")
    elsewhere = Site("added.py", "describe", "locator.evaluate", worlds.PAGES_WORLD_ELEMENT, WHY, script="FIRST")
    uses, _ = _uses(tmp_path, TWO_SCRIPTS)

    unlisted, stale = worlds.audit(uses, [gone, elsewhere])

    assert len(unlisted) == 2
    assert stale == [
        "app/added.py in read: locator.evaluate(THIRD): listed 1, found 0",
        "app/added.py in describe: locator.evaluate(FIRST): listed 1, found 0",
    ]
