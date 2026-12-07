"""Against real Chromium: tests/_page_script_recorder.py names who asked for each script and the world it ran in,
and the controller's actions run nothing outside its own world that tests/_page_script_worlds.py does not list.

The recorder tells a script's world from the message that carried it. These tests hold that reading against the
renderer's own account: a DevTools session that only listens is told, for every script Chromium compiles, the
execution context it was compiled in (`Debugger.scriptParsed`). Same harness as test_element_ids.py: pages served
locally, the real BrowserManager.
"""

from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from playwright.async_api import Error as PlaywrightError

from app.browser.element_scripts import ELEMENT_FOCUS_SCRIPT
from app.browser.element_world import WORLD_NAME
from app.browser.services import bot_challenge
from app.browser.services.bot_challenge import CHALLENGE_PROBE_SCRIPT, BrowserBotChallengeService
from app.models import BrowserActionDecision
from app.tool_gateway import McpToolGateway
from app.tool_gateway.drag import drag_drop
from app.tool_inputs import DragDropInput, FindElementsInput
from tests import _page_script_recorder as recorder
from tests._page_script_recorder import CONTROLLERS_WORLD, PAGES_WORLD
from tests.test_element_ids import _shared_chromium, browser_env, pytestmark  # noqa: F401

THIS = Path(__file__).name
CHALLENGE = "browser/services/bot_challenge.py"
PAGE = """<title>start</title>
<button id="close" onclick="document.title='CLOSED'">Close</button>
<button id="menu" onmouseenter="document.title='HOVERED'">Menu</button>
<select id="size" aria-label="Size" onchange="document.title='SIZE ' + this.value">
  <option value="s">small</option><option value="l">large</option></select>
<input id="file" type="file" aria-label="Attachment" onchange="document.title='FILE ' + this.files[0].name">
<form id="search" action="/results"><input name="q" aria-label="Query" value="shoes"><button id="go">Go</button></form>
<div style="position:relative;width:200px"><input aria-label="Under"><div style="position:absolute;inset:0"></div></div>
<div id="from" draggable="true" style="width:40px;height:40px">from</div>
<div id="to" style="width:80px;height:80px;margin-top:20px">to</div>
<div style="height:2000px"></div>
<script>window.loaded = true</script>
"""
RESULTS = "<title>results</title><a href='/'>home</a>"
# The page's own scripts: its script element, and the handlers its elements are written with. Tags in any case, and
# any end tag the browser accepts, as app/docs_pages.py reads them.
PAGES_OWN = {
    handler or script
    for handler, script in re.findall(r'on\w+="([^"]*)"|<script>(.*?)</script\b[^>]*>', PAGE, re.S | re.I)
}

# What the renderer says of a script: the context it was compiled in.
DEFAULT_CONTEXT = "the frame's default context"
THE_WORLD = f"an isolated context named {WORLD_NAME!r}"
ANOTHER_WORLD = "an isolated context named 'another-world'"
GONE = "a script whose document went before its source was read"
_MARK = re.compile(r"world-check: ([\w. ]+)")


def _marked(name: str) -> str:
    return f"'world-check: {name}'"


class _Renderer:
    """A DevTools session on a page that sends nothing but its own setup: what it is told of each script compiled."""

    def __init__(self, session: Any) -> None:
        self._session = session
        self._contexts: dict[int, dict[str, Any]] = {}
        self._parsed: list[tuple[str, str, str]] = []
        self.compiled: dict[str, set[str]] = {}
        self._sources: dict[str, str] = {}
        self._in_default: list[str] = []

    async def listen(self) -> None:
        self._session.on("Runtime.executionContextCreated", self._created)
        self._session.on("Debugger.scriptParsed", self._script_parsed)
        await self._session.send("Runtime.enable")
        await self._session.send("Debugger.enable")
        await self._session.send("Debugger.setSkipAllPauses", {"skip": True})

    def _created(self, event: dict[str, Any]) -> None:
        self._contexts[event["context"]["id"]] = event["context"]

    def _script_parsed(self, event: dict[str, Any]) -> None:
        # Named as the event arrives: the context it speaks of was announced before it.
        context = self._contexts.get(event["executionContextId"], {})
        if (event.get("executionContextAuxData") or {}).get("isDefault"):
            where = DEFAULT_CONTEXT
        else:
            where = f"an isolated context named {context.get('name')!r}"
        self._parsed.append((event["scriptId"], event["hash"], where))

    def context(self, *, default: bool, name: str = "") -> dict[str, Any]:
        """The latest context announced for the main frame: its default one, or the isolated one called `name`."""
        matching = [
            context
            for context in self._contexts.values()
            if context["auxData"]["isDefault"] is default and context["name"] == name
        ]
        return matching[-1]

    async def read(self) -> None:
        """Take in the scripts parsed since the last read, by the marks their sources hold. A script of its own,
        sent last, is answered after every event before it. Chromium keeps a script's source while its document
        stands, so this is asked before the document goes; a source already gone is passed over, and its mark is
        then missing from `compiled`, which the test compares whole."""
        await self._session.send("Runtime.evaluate", {"expression": _marked("the listener")})
        parsed, self._parsed = self._parsed, []
        for script_id, hashed, where in parsed:
            if where == DEFAULT_CONTEXT:
                self._in_default.append(hashed)
            try:
                source = (await self._session.send("Debugger.getScriptSource", {"scriptId": script_id}))["scriptSource"]
            except PlaywrightError as error:
                if "No script for id" not in error.message:
                    raise
                continue
            self._sources[hashed] = source
            for name in _MARK.findall(source):
                self.compiled.setdefault(name, set()).add(where)

    def in_default(self) -> list[str]:
        """The source of each script compiled in a default context. One whose source had gone is known by
        Chromium's hash of it, where the same text was read in another document; it is GONE where none was."""
        return [self._sources.get(hashed, GONE) for hashed in self._in_default]


# Each marked script: where the renderer compiled it, and the world the recorder put it in.
PLAYWRIGHT_EVALUATES = {
    "page.evaluate",
    "locator.evaluate",
    "handle.evaluate",
    "evaluate_handle",
    "eval_on_selector",
    "eval_on_selector_all",
    "evaluate_all",
    "wait_for_function",
    "add_script_tag",
    "add_init_script",
    "set_content",
}
AGREED = {
    **{name: (DEFAULT_CONTEXT, PAGES_WORLD) for name in PLAYWRIGHT_EVALUATES},
    # The controller's own way: its world's call.
    "element_ids.evaluate": (THE_WORLD, CONTROLLERS_WORLD),
    # DevTools calls: with no context, and with the one Chromium answered for the world's name.
    "the listener": (DEFAULT_CONTEXT, PAGES_WORLD),
    "Runtime.evaluate": (DEFAULT_CONTEXT, PAGES_WORLD),
    "callFunctionOn in the world": (THE_WORLD, CONTROLLERS_WORLD),
    "evaluate in the world": (THE_WORLD, CONTROLLERS_WORLD),
    # Each method names its context by a parameter of its own: Chromium passes over another method's.
    "evaluate naming executionContextId": (DEFAULT_CONTEXT, PAGES_WORLD),
    "callFunctionOn in the default context": (DEFAULT_CONTEXT, PAGES_WORLD),
}
# Calls the recorder has no answer of Chromium's for: it counts each as the page's world, wherever it ran.
NOT_VOUCHED_FOR = {
    "evaluate by a unique id": (THE_WORLD, PAGES_WORLD),
    "callFunctionOn on another session": (THE_WORLD, PAGES_WORLD),
    "callFunctionOn in a world of another name": (ANOTHER_WORLD, PAGES_WORLD),
}


async def test_the_recorder_and_the_renderer_agree_on_the_world_of_each_script(tmp_path: Path) -> None:
    """Each way of running a script is used once with a script that holds a mark of its own. Where the renderer
    compiled it and the world the recorder gave it are compared: the recorder puts in the controller's world only
    what the renderer compiled in the isolated context of that name, and everything the renderer compiled in a
    frame's default context is, to the recorder, in the page's world."""
    async with browser_env(tmp_path, {"/": PAGE}) as env:
        session_id = await env.create("/")
        page = env.page(session_id)
        renderer = _Renderer(await page.context.new_cdp_session(page))
        await renderer.listen()
        assert recorder.take_unlisted() == []

        # What Playwright evaluates.
        button = page.locator("#close")
        handle = await button.element_handle()
        await page.evaluate(f"() => {_marked('page.evaluate')}")
        await button.evaluate(f"(element) => {_marked('locator.evaluate')}")
        await handle.evaluate(f"(element) => {_marked('handle.evaluate')}")
        await button.evaluate_handle(f"(element) => ({{kept: {_marked('evaluate_handle')}}})")
        await page.eval_on_selector("#close", f"(element) => {_marked('eval_on_selector')}")
        await page.eval_on_selector_all("button", f"(elements) => {_marked('eval_on_selector_all')}")
        await page.locator("button").evaluate_all(f"(elements) => {_marked('evaluate_all')}")
        await page.wait_for_function(f"() => {_marked('wait_for_function')}")
        await page.add_script_tag(content=f"window.added = {_marked('add_script_tag')}")

        # The controller's own code: a script through its world.
        in_the_world = f"(arg, elementIds) => {_marked('element_ids.evaluate')}"
        assert await env.manager.element_ids.evaluate(page, in_the_world) == "world-check: element_ids.evaluate"

        # DevTools calls of this test's own.
        cdp = await page.context.new_cdp_session(page)
        other_session = await page.context.new_cdp_session(page)
        frame = (await cdp.send("Page.getFrameTree"))["frameTree"]["frame"]["id"]
        await cdp.send("Runtime.evaluate", {"expression": _marked("Runtime.evaluate")})
        world = await cdp.send("Page.createIsolatedWorld", {"frameId": frame, "worldName": WORLD_NAME})
        there = {"executionContextId": world["executionContextId"]}
        await cdp.send(
            "Runtime.callFunctionOn",
            {"functionDeclaration": f"() => {_marked('callFunctionOn in the world')}", **there},
        )
        await cdp.send(
            "Runtime.evaluate",
            {"expression": _marked("evaluate in the world"), "contextId": there["executionContextId"]},
        )
        await cdp.send("Runtime.evaluate", {"expression": _marked("evaluate naming executionContextId"), **there})
        with pytest.raises(PlaywrightError, match="Either objectId or executionContextId or uniqueContextId"):
            await cdp.send(
                "Runtime.callFunctionOn", {"functionDeclaration": "() => 1", "contextId": there["executionContextId"]}
            )
        await other_session.send(
            "Runtime.callFunctionOn",
            {"functionDeclaration": f"() => {_marked('callFunctionOn on another session')}", **there},
        )
        await cdp.send(
            "Runtime.evaluate",
            {
                "expression": _marked("evaluate by a unique id"),
                "uniqueContextId": renderer.context(default=False, name=WORLD_NAME)["uniqueId"],
            },
        )
        await cdp.send(
            "Runtime.callFunctionOn",
            {
                "functionDeclaration": f"() => {_marked('callFunctionOn in the default context')}",
                "executionContextId": renderer.context(default=True)["id"],
            },
        )
        another = await cdp.send("Page.createIsolatedWorld", {"frameId": frame, "worldName": "another-world"})
        await cdp.send(
            "Runtime.callFunctionOn",
            {
                "functionDeclaration": f"() => {_marked('callFunctionOn in a world of another name')}",
                "executionContextId": another["executionContextId"],
            },
        )
        await renderer.read()

        # A script for every new document, and markup that holds one: each runs as its document loads.
        await page.add_init_script(f"window.prepared = {_marked('add_init_script')}")
        await page.reload()
        await renderer.read()
        await page.set_content(f"<title>written</title><script>window.written = {_marked('set_content')}</script>")
        await renderer.read()
        recorded: dict[str, set[str]] = {}
        for run in recorder.runs:
            for name in _MARK.findall(run.script):
                recorded.setdefault(name, set()).add(run.world)

    expected = {**AGREED, **NOT_VOUCHED_FOR}
    assert renderer.compiled == {name: {where} for name, (where, _) in expected.items()}
    assert recorded == {name: {world} for name, (_, world) in expected.items()}
    # The two readings side by side, whatever the tables above say.
    for name, worlds in recorded.items():
        if worlds == {CONTROLLERS_WORLD}:
            assert renderer.compiled[name] == {THE_WORLD}, name
        if renderer.compiled[name] == {DEFAULT_CONTEXT}:
            assert worlds == {PAGES_WORLD}, name


# What Playwright compiles in a default context to evaluate there what it was sent, and for any element it keeps a
# handle of: its two bundles, the function it calls a script through, and a handle's preview.
PLAYWRIGHT_EVALUATING = re.compile(
    r"\(\(utilityScript, \.\.\.args\) => utilityScript\.evaluate\(\.\.\.args\)\)"
    r'|\(injected, e\) => "JSHandle@" \+ injected\.previewNode\(e\)'
    r"|\s*\(\(\) => \{\s*const module = \{\};.*"
    r"return new \(module\.exports\.(?:UtilityScript|InjectedScript)\(\)\)\(globalThis, [^\n]*\);\s*\}\)\(\);\s*",
    re.DOTALL,
)
# And only for a run of its kind, which SITES lists: for a trace with snapshots, the function that takes them,
# installed in each document, and each call of it; on an element's handle, what finds the handle's frame.
PLAYWRIGHT_SNAPSHOTS = re.compile(
    r"\(\(\) => \{\s*\(function frameSnapshotStreamer\(.*"
    r'|window\["__playwright_snapshot_streamer_[0-9a-f]+"\]\.captureSnapshot\(.*\)',
    re.DOTALL,
)
PLAYWRIGHT_FINDING_A_FRAME = re.compile(
    r"\(node\) => \{\s*const doc = node;.*ownerDocument\.documentElement : null;\s*\}", re.DOTALL
)
PLAYWRIGHTS_OWN = {"tracingStart": PLAYWRIGHT_SNAPSHOTS, "ownerFrame": PLAYWRIGHT_FINDING_A_FRAME}
PRESETS = ("text", "fast", "normal", "rich")


@pytest.mark.parametrize("tracing", [False, True], ids=["as a session is set up", "with ENABLE_TRACING on"])
async def test_every_script_an_action_compiles_in_a_pages_default_context_is_accounted_for(
    tmp_path: Path, tracing: bool
) -> None:
    """Every kind of action is driven, by selector and by element_id where it takes either, with the renderer
    listening. Each script Chromium compiled in a frame's default context is then one of: the served page's own;
    the text of a run the recorder kept; what Playwright compiles to evaluate such a run, and for any element it
    keeps a handle of; and what Playwright compiles of its own for a run of a kind the recorder kept and SITES
    lists (a trace started with snapshots, a file handed to an element's handle). Anything else is named. The
    recorder reads the messages Playwright's client sends, and tests/_page_script_worlds.py the source: this reads
    neither, only what ran."""
    async with browser_env(tmp_path, {"/": PAGE, "/results": RESULTS}) as env:
        manager = env.manager
        manager.settings.enable_tracing = tracing
        session_id = await env.create("/")
        page = env.page(session_id)
        renderer = _Renderer(await page.context.new_cdp_session(page))
        await renderer.listen()
        (Path(manager.settings.upload_root) / "report.txt").write_text("quarterly", encoding="utf-8")
        gateway = McpToolGateway(manager=manager, orchestrator=SimpleNamespace(), job_queue=SimpleNamespace())
        decision = BrowserActionDecision(action="click", reason="closes it", risk_category="read", selector="#close")

        async def by_element_id(act: Any, label: str, **more: Any) -> None:
            await act(session_id, element_id=(await env.element(session_id, label))["element_id"], **more)

        for act in (
            *(lambda preset=preset: manager.observe(session_id, preset=preset) for preset in PRESETS),
            lambda: manager.click(session_id, selector="#close"),
            lambda: by_element_id(manager.click, "Close"),
            lambda: manager.click(session_id, x=30, y=30),
            lambda: manager.execute_decision(session_id, decision),
            lambda: by_element_id(manager.type, "Query", text="boots"),
            lambda: manager.type(session_id, selector="[name=q]", text="shoes"),
            lambda: by_element_id(manager.type, "Under", text="socks"),  # under a cover: focused by a script
            lambda: manager.hover(session_id, selector="#menu"),
            lambda: by_element_id(manager.hover, "Menu"),
            lambda: manager.select_option(session_id, selector="#size", value="l"),
            lambda: by_element_id(manager.select_option, "Size", value="s"),
            lambda: manager.upload(session_id, file_path="report.txt", approved=False, selector="#file"),
            lambda: by_element_id(manager.upload, "Attachment", file_path="report.txt", approved=False),
            lambda: drag_drop(
                manager, DragDropInput(session_id=session_id, source_selector="#from", target_selector="#to")
            ),
            lambda: manager.press(session_id, "Tab"),
            lambda: manager.scroll(session_id, 0, 200),
            lambda: manager.capture_screenshot(session_id),
            lambda: gateway._find_elements(FindElementsInput(session_id=session_id, selector="button")),
            lambda: manager.navigate(session_id, f"{env.origin}/results"),
            lambda: manager.go_back(session_id),
            lambda: manager.go_forward(session_id),
            lambda: manager.reload(session_id),
        ):
            await act()
            await renderer.read()
        runs = list(recorder.runs)

    compiled = renderer.in_default()
    sent = {run.script.strip() for run in runs if run.world == PAGES_WORLD}  # as Playwright evaluates it
    kinds = {run.kind for run in runs}
    snapshots = [source for source in compiled if PLAYWRIGHT_SNAPSHOTS.fullmatch(source)]
    unaccounted = [
        " ".join(source.split())[:200]
        for source in compiled
        if not (
            source in PAGES_OWN
            or source in sent
            or PLAYWRIGHT_EVALUATING.fullmatch(source)
            or any(kind in kinds and form.fullmatch(source) for kind, form in PLAYWRIGHTS_OWN.items())
        )
    ]
    assert not unaccounted, (
        "Chromium compiled, in a frame's default context, a script that is neither the page's own nor a run the "
        "recorder kept:\n  " + "\n  ".join(dict.fromkeys(unaccounted))
    )
    # What was looked at: the page's own scripts, the script of a run the controller's code asked for, the
    # snapshots only of a trace, and the focus script of the field under a cover.
    assert PAGES_OWN <= set(compiled) and CHALLENGE_PROBE_SCRIPT in compiled
    assert ("tracingStart" in kinds, bool(snapshots)) == (tracing, tracing) and "ownerFrame" in kinds
    assert any(ELEMENT_FOCUS_SCRIPT in run.script for run in runs if run.world == CONTROLLERS_WORLD)
    asked = {(run.caller.path, run.caller.function, run.world) for run in runs if run.caller and run.caller.in_app}
    assert asked >= {
        ("browser/element_world.py", "PageWorld._send", CONTROLLERS_WORLD),
        (CHALLENGE, "BrowserBotChallengeService.check", PAGES_WORLD),
    }


def _asks(page: Any, script: str) -> Any:
    """Make the call, and leave the awaiting of it to the caller."""
    return page.evaluate(script)


async def test_a_script_is_put_down_to_the_code_that_asked_whichever_task_sends_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A call made in one place and awaited in a task of its own is sent from a stack that holds no code of app/ or
    tests/ at all: the recorder names the function that made the call all the same. So for the controller's own: the
    challenge probe makes its call, and a bounded wait awaits it."""
    on_the_stack: dict[str, recorder.Caller | None] = {}
    record = recorder.record

    def record_with_the_stack(message: str, script: Any, world: str, told_by: str) -> None:
        on_the_stack[script] = recorder.calling_code(sys._getframe(1))
        record(message, script, world, told_by)

    monkeypatch.setattr(recorder, "record", record_with_the_stack)
    async with browser_env(tmp_path, {"/": PAGE}) as env:
        session_id = await env.create("/")
        page = env.page(session_id)
        assert recorder.take_unlisted() == []

        await _asks(page, "() => 'awaited where it was made'")
        await asyncio.ensure_future(_asks(page, "() => 'awaited in a task of its own'"))
        await asyncio.gather(_asks(page, "() => 'gathered'"), _asks(page, "() => 'gathered beside it'"))
        await asyncio.wait_for(_asks(page, "() => 'bounded'"), timeout=10)
        assert await BrowserBotChallengeService().check(SimpleNamespace(page=page)) is None
        callers = {run.script: run.caller for run in recorder.runs}

    for script in (
        "awaited where it was made",
        "awaited in a task of its own",
        "gathered",
        "gathered beside it",
        "bounded",
    ):
        caller = callers[f"() => '{script}'"]
        assert (caller.path, caller.function, caller.in_app) == (THIS, "_asks", False), script
    for script in ("awaited in a task of its own", "gathered", "gathered beside it"):
        assert on_the_stack[f"() => '{script}'"] is None, script
    probe = callers[CHALLENGE_PROBE_SCRIPT]
    assert (probe.path, probe.function, probe.in_app) == (CHALLENGE, "BrowserBotChallengeService.check", True)


async def test_a_script_the_table_does_not_pin_for_its_function_is_recorded_as_unlisted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The challenge probe evaluates one text in the page's world, which SITES pins. With that text nothing is
    recorded as unlisted; with another text under the same name, the run is, by the function that made the call."""
    async with browser_env(tmp_path, {"/": PAGE}) as env:
        session_id = await env.create("/")
        session = SimpleNamespace(page=env.page(session_id))

        assert await BrowserBotChallengeService().check(session) is None
        assert recorder.unlisted() == []

        monkeypatch.setattr(bot_challenge, "CHALLENGE_PROBE_SCRIPT", "() => ({title: document.title})")
        assert await BrowserBotChallengeService().check(session) is None
        unlisted = recorder.take_unlisted()

    assert len(unlisted) == 1
    assert re.fullmatch(
        r"app/browser/services/bot_challenge\.py:\d+ in BrowserBotChallengeService\.check ran a script outside the "
        r"controller's world that tests/_page_script_worlds\.py does not hold for that function "
        r"\(Frame\.evaluateExpression; what Playwright evaluates, it evaluates in the page's world\): "
        r"\(\) => \(\{title: document\.title\}\)",
        unlisted[0],
    ), unlisted[0]
