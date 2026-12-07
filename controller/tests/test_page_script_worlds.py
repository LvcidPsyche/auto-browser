"""Every place under app/ that can run script in a browser is listed in tests/_page_script_worlds.py with its world.

The first tests hold SITES against the source as it is: a use the table lacks fails, and so does an entry whose use
is gone, or whose script is another text than the one its pin was taken from. The rest run the reader on small trees
of their own, one for each way a use can be written, and check what tests/_page_script_recorder.py takes from the
table.
"""

from __future__ import annotations

import re
import textwrap
from html.parser import HTMLParser
from pathlib import Path

import pytest

from app.browser import prefetch
from app.routes import system
from tests import _page_script_worlds as worlds
from tests._page_script_worlds import ANY_SCRIPT, PLAYWRIGHTS_OWN, Site

# What Playwright evaluates on an element, in the page's world: the calls, and the scripts they run. A change to
# either is a change to SITES and to the number here.
PAGES_WORLD_ELEMENT_CALLS = 15
PAGES_WORLD_ELEMENT_SCRIPTS = 12


def test_every_use_under_app_is_listed() -> None:
    uses, _ = worlds.found()
    unlisted, _ = worlds.audit(uses, worlds.SITES)

    assert not unlisted, (
        f"app/ can run script in a browser at a place SITES does not list. {worlds.ADVICE}:\n  " + "\n  ".join(unlisted)
    )


def test_every_entry_is_in_the_source() -> None:
    uses, _ = worlds.found()
    _, stale = worlds.audit(uses, worlds.SITES)

    assert not stale, "SITES lists a use the source does not hold as listed:\n  " + "\n  ".join(stale)


def test_each_entry_is_one_use_with_a_pin_and_a_reason() -> None:
    keys = [(site.path, site.function, site.use, site.script) for site in worlds.SITES]

    assert len(set(keys)) == len(keys)
    for site in worlds.SITES:
        assert site.why.strip() and site.count >= 1, site
        assert site.pin in (None, ANY_SCRIPT, PLAYWRIGHTS_OWN) or re.fullmatch("[0-9a-f]{12}", site.pin), site


def _fixed(site: Site) -> bool:
    return site.pin not in (None, ANY_SCRIPT, PLAYWRIGHTS_OWN)


def test_each_pinned_script_is_the_text_its_entry_names() -> None:
    """A pin is the digest of the text its entry's script names, as its module is imported. A change to that text is
    a change to its entry's pin; and what a function sends is held against the pin, whatever its name holds as it is
    sent (tests/_page_script_recorder.py)."""
    changed = [
        f"app/{site.path} in {site.function}: {site.use}({site.script}): its text digests to {read}, not {site.pin}"
        for site in worlds.SITES
        if _fixed(site) and (read := worlds.digest(worlds.text_of(site))) != site.pin
    ]

    assert not changed, "the text of a listed script is not the one SITES pins:\n  " + "\n  ".join(changed)


def test_the_element_reads_in_the_pages_world_are_counted() -> None:
    """Fifteen Playwright calls run twelve scripts on an element there, each a text fixed in the source: none is put
    together as the program runs. Beside them, only the calls for which Playwright evaluates an expression of its
    own."""
    reads = [site for site in worlds.SITES if site.world == worlds.PAGES_WORLD_ELEMENT]
    calls = sum(site.count for site in reads if site.use.rpartition(".")[2] in worlds.SCRIPT_CALLS)
    pins = {site.pin for site in reads} - {None, PLAYWRIGHTS_OWN}

    assert ANY_SCRIPT not in pins
    assert (calls, len(pins)) == (PAGES_WORLD_ELEMENT_CALLS, PAGES_WORLD_ELEMENT_SCRIPTS)


def test_a_function_may_send_outside_the_controllers_world_only_what_the_table_holds_for_it() -> None:
    """tests/test_page_script_recorder.py judges runs by this. Here: what a parameter handed on comes to."""
    expressions = {
        ("Runtime.evaluate", worlds.digest(text)) for text in (prefetch._READY, prefetch._GET, prefetch._SET)
    }

    # A parameter handed on: the scripts its callers name, by the message the function itself sends. The function
    # that names them sends nothing.
    assert worlds.allowed("browser/prefetch.py", "_set_pref.evaluate") == expressions
    assert worlds.allowed("browser/prefetch.py", "_set_pref") == frozenset()
    assert worlds.allowed("routes/system.py", "_render_fixture") == {
        ("setContent", worlds.digest(system._DEEP_HEALTH_HTML))
    }
    assert worlds.allowed("routes/system.py", "run_deep_health_probe") == frozenset()
    # A script put together as the program runs: any, by its one kind of message.
    assert worlds.allowed("tool_gateway/gateway.py", "McpToolGateway._eval_js") == {("evaluateExpression", ANY_SCRIPT)}
    # Listed in the controller's world only, as reaching no browser, as making a session's pages: nothing.
    assert worlds.allowed("browser/element_world.py", "PageWorld._call") == frozenset()
    assert worlds.allowed("routes/share.py", "create_share_router.shared_observe") == frozenset()
    assert worlds.allowed("browser/services/sessions.py", "BrowserSessionService.enable_shadow_browse") == frozenset()


class _Markup(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.elements: set[str] = set()
        self.attributes: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.elements.add(tag)
        self.attributes |= {name for name, _ in attrs}


def test_the_deep_health_page_is_markup_that_holds_no_script() -> None:
    """SITES lists the probe's `set_content` as written to a page of the controller's own: what it writes is this
    markup, which has no script element, no handler attribute and nothing that loads another document."""
    markup = _Markup()
    markup.feed(system._DEEP_HEALTH_HTML)

    assert markup.elements == {"html", "head", "meta", "title", "body", "main"}
    assert markup.attributes == {"lang", "charset", "data-ab-deep-health"}


async def test_the_deep_health_probe_renders_that_markup(monkeypatch: pytest.MonkeyPatch) -> None:
    """SITES pins what `_render_fixture` is handed by the name its caller passes, a local. This is what that local
    holds as the probe runs."""
    rendered: list[tuple[object, str]] = []
    browser = object()

    async def the_browser(manager: object) -> object:
        return browser

    async def render(browser: object, markup: str) -> None:
        rendered.append((browser, markup))

    monkeypatch.setattr(system, "_wait_for_browser", the_browser)
    monkeypatch.setattr(system, "_render_fixture", render)

    assert (await system.run_deep_health_probe(object()))["status"] == "ok"
    assert rendered == [(browser, system._DEEP_HEALTH_HTML)]


Uses = tuple[list[worlds.Found], dict[worlds.Found, list[worlds.Found]]]


def _uses(tmp_path: Path, source: str, any_script: frozenset[str] = frozenset(), **more: str) -> Uses:
    for name, text in {"added": source, **more}.items():
        (tmp_path / f"{name}.py").write_text(textwrap.dedent(text), encoding="utf-8")
    return worlds.read(tmp_path, any_script=any_script)


def _unlisted(tmp_path: Path, source: str, *sites: Site, **more: str) -> list[str]:
    return worlds.audit(_uses(tmp_path, source, **more)[0], list(sites))[0]


# Each way a use can be written: the statements of a function `act`, and the use the reader finds in them.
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
    "a DevTools method in a message": (
        "await session.send('Target.sendMessageToTarget', {'message': {'method': 'Runtime.callFunctionOn'}})",
        '"callFunctionOn"',
    ),
    "a DevTools method in the text of a message": (
        """MESSAGE = '{"method": "Page.addScriptToEvaluateOnNewDocument", "params": {"source": "1"}}'""",
        '"addScriptToEvaluateOnNewDocument"',
    ),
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


@pytest.mark.parametrize(
    "sent",
    [
        '"Page.reload", {"scriptToEvaluateOnLoad": SCRIPT}',
        '"Target.exposeDevToolsProtocol", PARAMS',
        '"DOM.setOuterHTML", PARAMS',
        '"DOM.setAttributeValue", PARAMS',
        '"DOM.setAttributesAsText", PARAMS',
        '"Debugger.setBreakpoint", PARAMS',
        '"Debugger.setBreakpointByUrl", PARAMS',
        '"Debugger.setBreakpointOnFunctionCall", PARAMS',
        '"Debugger.setScriptSource", PARAMS',
        '"Fetch.fulfillRequest", PARAMS',
    ],
)
def test_a_devtools_method_that_takes_script_or_markup_is_a_use(tmp_path: Path, sent: str) -> None:
    source = f"""
    async def send(session):
        await session.send({sent})
    """

    assert len(_unlisted(tmp_path, source)) == 1


def test_a_devtools_reload_that_names_no_script_is_no_use(tmp_path: Path) -> None:
    source = """
    async def again(session):
        await session.send("Page.reload", {"ignoreCache": True})
    """

    assert _unlisted(tmp_path, source) == []


def test_a_function_of_a_listed_name_is_read_by_its_uses(tmp_path: Path) -> None:
    """The function itself is no use: the script call inside it is one, and so is each call of it."""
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


def test_a_carrier_looked_up_by_its_name_is_a_use(tmp_path: Path) -> None:
    source = """
    import sys

    async def ended(handle, script):
        return await handle.evaluate(script)

    async def stop(handle):
        await getattr(sys.modules[__name__], "ended")(handle, "(seen) => seen.stop()")
    """

    assert 'app/added.py:8 in stop: "ended"' in _unlisted(tmp_path, source)


def test_an_expression_nested_past_pythons_own_depth_is_read(tmp_path: Path) -> None:
    source = "TOTAL = " + " + ".join(["1"] * 1500) + '\nMARKUP = "<script>"\n'

    assert _unlisted(tmp_path, source) == ['app/added.py:2 in <module>: "<script"']


def test_a_docstring_that_names_a_call_is_no_use_of_it(tmp_path: Path) -> None:
    source = '''
    def describe():
        """Nothing here calls Runtime.evaluate, or page.evaluate."""
    '''

    assert _unlisted(tmp_path, source) == []


def test_a_script_handed_through_a_function_is_a_use_where_it_is_named(tmp_path: Path) -> None:
    """A function that passes a parameter on as the script is a carrier: each call of it is read as a use, with the
    script that call names."""
    source = """
    async def ended(handle, script):
        return await handle.evaluate(script)

    async def stop(handle):
        await ended(handle, "(seen) => seen.stop()")
        await ended(script=STOP, handle=handle)
    """
    uses, callers = _uses(tmp_path, source)

    assert [str(use) for use in uses] == [
        "app/added.py:3 in ended: handle.evaluate(script)",
        "app/added.py:6 in stop: ended('(seen) => seen.stop()')",
        "app/added.py:7 in stop: ended(STOP)",
    ]
    assert {str(use): sorted(map(str, calls)) for use, calls in callers.items()} == {
        "app/added.py:3 in ended: handle.evaluate(script)": [
            "app/added.py:6 in stop: ended('(seen) => seen.stop()')",
            "app/added.py:7 in stop: ended(STOP)",
        ]
    }


def test_a_script_handed_through_two_functions_or_a_method_is_followed_to_where_it_is_named(tmp_path: Path) -> None:
    source = """
    class Reader:
        async def _run(self, locator, script):
            return await locator.evaluate(script)

        async def _read(self, script, locator):
            return await self._run(locator, script)

        async def title(self, locator):
            return await self._read("() => document.title", locator)
    """
    other = """
    async def elsewhere(reader, locator):
        return await reader._read("() => 2", locator)
    """

    uses, _ = _uses(tmp_path, source, other=other)

    assert [str(use) for use in uses] == [
        "app/added.py:4 in Reader._run: locator.evaluate(script)",
        "app/added.py:7 in Reader._read: self._run(script)",
        "app/added.py:10 in Reader.title: self._read('() => document.title')",
        "app/other.py:3 in elsewhere: reader._read('() => 2')",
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


def test_a_script_handed_to_a_function_inside_another_is_named_only_there(tmp_path: Path) -> None:
    """A DevTools method named in a string, in a function that takes the method's script parameter: the function
    hands it on. One defined inside another is called only there, so a call of its name elsewhere is none of it."""
    uses, callers = _uses(tmp_path, SENT_ON)
    sent, first, second, other = uses

    assert str(sent) == 'app/added.py:4 in set_pref.evaluate: "Runtime.evaluate"'
    assert (
        sorted(map(str, callers[sent]))
        == [str(first), str(second)]
        == [
            "app/added.py:7 in set_pref: evaluate(READY)",
            "app/added.py:8 in set_pref: evaluate(GET)",
        ]
    )
    assert str(other) == "app/added.py:11 in elsewhere: locator.evaluate(OTHER)" and len(uses) == 4


def test_a_function_that_hands_a_script_on_may_send_what_its_own_callers_name(tmp_path: Path) -> None:
    """By the entries that hold its callers, found as the reader found them: not by an entry elsewhere whose use
    ends in its name. And an entry that names a script for it allows nothing in its own function."""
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


def test_only_an_entry_of_a_class_that_sends_allows_a_script(tmp_path: Path) -> None:
    source = """
    async def read(locator):
        return await locator.evaluate(SCRIPT)
    """
    uses, callers = _uses(tmp_path, source)

    for world in (worlds.CONTROLLERS_WORLD, worlds.NO_BROWSER, worlds.SESSION_PAGES):
        site = Site("added.py", "read", "locator.evaluate", world, WHY, script="SCRIPT", pin=ANY_SCRIPT)
        assert worlds.allowances(uses, callers, [site]) == {}, world
    for world in worlds.SENDING:
        site = Site("added.py", "read", "locator.evaluate", world, WHY, script="SCRIPT", pin=ANY_SCRIPT)
        assert worlds.allowances(uses, callers, [site]) == {("added.py", "read"): {("evaluateExpression", ANY_SCRIPT)}}


def test_every_use_of_a_function_that_runs_any_script_is_read(tmp_path: Path) -> None:
    """A function whose entry is ANY_SCRIPT runs the script its caller gives it. So each reference to its name is a
    use, wherever it is and however it is written."""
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


def test_a_carrier_kept_under_another_name_is_a_use(tmp_path: Path) -> None:
    source = """
    async def ended(handle, script):
        return await handle.evaluate(script)

    async def stop(handle):
        end = ended
        await end(handle, "(seen) => seen.stop()")
    """

    assert "app/added.py:6 in stop: ended" in _unlisted(tmp_path, source)


def test_a_carrier_or_a_call_renamed_as_it_is_imported_is_a_use(tmp_path: Path) -> None:
    """What a module calls by a name of its own is not read by the name it was written under: the import that
    renames it is the use."""
    source = """
    async def ended(handle, script):
        return await handle.evaluate(script)
    """
    other = """
    from added import ended as end
    from elsewhere import evaluate as run, describe as told

    async def stop(handle, page):
        await end(handle, "(seen) => seen.stop()")
        await run(page, "() => 1")
    """

    uses = [str(use) for use in _uses(tmp_path, source, other=other)[0]]

    assert uses == [
        "app/added.py:3 in ended: handle.evaluate(script)",
        "app/other.py:2 in <module>: ended as end",
        "app/other.py:3 in <module>: evaluate as run",
    ]


def test_a_call_that_is_not_followed_makes_no_carrier(tmp_path: Path) -> None:
    """`found()` does not follow what SITES places in the controller's world: there the first argument is the page,
    and the function that passes its page on is no carrier of a script."""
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


def test_an_entry_with_a_script_holds_only_the_calls_that_pass_it(tmp_path: Path) -> None:
    first = Site("added.py", "read", "locator.evaluate", worlds.PAGES_WORLD_ELEMENT, WHY, script="FIRST")
    uses, _ = _uses(tmp_path, TWO_SCRIPTS)

    assert worlds.audit(uses, [first]) == (["app/added.py:4 in read: locator.evaluate(SECOND)"], [])


def test_an_entry_without_a_script_holds_every_other_use_so_spelled_in_its_function(tmp_path: Path) -> None:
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
