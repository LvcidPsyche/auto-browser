"""Against real Chromium: tests/_page_script_recorder.py names who asked for each script and the world it ran in,
and the controller's actions run nothing outside its own world that tests/_page_script_worlds.py does not list.

The recorder tells a script's world from the message that carried it. These tests hold that reading against the
renderer's own account, read by DevTools sessions of the test's own that send a page nothing but their setup and their
reads: for each script they are told was compiled, the execution context it was compiled in
(`Debugger.scriptParsed`), and the markup of each document (the DOM domain). Same harness as test_element_ids.py:
pages served locally, the real BrowserManager.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, get_args

import pytest
from playwright.async_api import Error as PlaywrightError

from app.browser.element_scripts import ELEMENT_FOCUS_SCRIPT
from app.browser.element_world import WORLD_NAME
from app.browser.services import bot_challenge
from app.browser.services.bot_challenge import CHALLENGE_PROBE_SCRIPT, BrowserBotChallengeService
from app.models import ActionName, BrowserActionDecision
from app.tool_gateway import McpToolGateway
from app.tool_gateway.drag import drag_drop
from app.tool_inputs import DragDropInput, FindElementsInput
from tests import _page_script_recorder as recorder
from tests._page_script_recorder import CONTROLLERS_WORLD, PAGES_WORLD
from tests._page_script_renderer import DEFAULT_CONTEXT, MARK, Renderer, listening, playwrights_bundle, served
from tests.test_element_ids import _SHARED, _shared_chromium, browser_env, pytestmark  # noqa: F401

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

SERVED = served(PAGE, RESULTS)
# The page's own scripts: its script element, and the handlers its elements are written with.
PAGES_OWN = {value for name, value in SERVED if name == "script" or name.startswith("on")}


THE_WORLD = f"an isolated context named {WORLD_NAME!r}"
ANOTHER_WORLD = "an isolated context named 'another-world'"


def _marked(name: str) -> str:
    return f"'world-check: {name}'"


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
    async with browser_env(tmp_path, {"/": PAGE}) as env, listening(_SHARED["browser"]) as renderer:
        session_id = await env.create("/")
        page = env.page(session_id)
        await renderer.read("the session's creation")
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
        await renderer.read("the calls in the world")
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
        await renderer.read("the calls")

        # A script for every new document, and markup that holds one: each runs as its document loads.
        await page.add_init_script(f"window.prepared = {_marked('add_init_script')}")
        await page.reload()
        await renderer.read("the reload")
        await page.set_content(f"<title>written</title><script>window.written = {_marked('set_content')}</script>")
        await renderer.read("set_content")
        recorded: dict[str, set[str]] = {}
        for run in recorder.runs:
            for name in MARK.findall(run.script):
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


FRAME = '<title>frame</title><button onclick="void 4">In a frame</button>'
# Each step of the test below: what it writes from the controller's world, into a new element of the page.
WRITES = {
    "a handler": "el.innerHTML = '<button oncontextmenu=\"void 0\">menu</button>'",
    "an address": "el.innerHTML = '<a href=\" javascript:void 0\">go</a>'",
    "a script": "el.append(Object.assign(document.createElement('script'), {text: 'void 1'}))",
    "a shadow root": "el.attachShadow({mode: 'closed'}).innerHTML = '<img src=\"data:,\">'",
    "a frame": "el.innerHTML = '<iframe srcdoc=\"<b onmouseover=void(2)>b</b>\"></iframe>'",
    "a frame of another site": 'el.innerHTML = `<iframe src="${arg}/frame"></iframe>`',
    "a popup": "window.open(`${arg}/frame`)",
}
READ = {
    ("oncontextmenu", "void 0"): "a handler",
    ("href", " javascript:void 0"): "an address",
    ("script", "void 1"): "a script",
    ("src", "data:,"): "a shadow root",
    ("srcdoc", "<b onmouseover=void(2)>b</b>"): "a frame",
    ("onmouseover", "void(2)"): "a frame",
    ("onload", "void 3"): "a tab at a data: address",
}
TAB_AT = 'data:text/html,<body onload="void 3">'
TARGET_AT = 'data:text/html,<body onload="void 5">'
# How long the test waits for Chromium to list a target it made at its address, and how often it looks.
TARGET_LISTED_SECONDS = 10.0
LISTED_POLL_SECONDS = 0.05


async def test_the_renderer_reads_what_a_step_wrote_in_each_kind_of_document(tmp_path: Path) -> None:
    """Steps of the test's own write, from the controller's world, each thing a document can hold that can run: in
    the page, in a closed shadow root, in a frame of the same site and in one of another site, in a popup, and in a
    tab opened at a data: address. The renderer reads each after the step that wrote it, with the address of its
    document; and it names the step after which a target was opened at a data: address, by Playwright or by
    Target.createTarget."""
    async with browser_env(tmp_path, {"/": RESULTS, "/frame": FRAME}) as env, listening(_SHARED["browser"]) as renderer:
        other_site = env.origin.replace("127.0.0.1", "localhost")
        env.manager.settings.allowed_hosts = "127.0.0.1,localhost"
        session_id = await env.create("/")
        page = env.page(session_id)

        async def write(step: str) -> None:
            script = (
                "(arg, ids) => { const el = document.body.appendChild(document.createElement('div')); "
                f"{WRITES[step]}; return true; }}"
            )
            origin = other_site if step == "a frame of another site" else env.origin
            if step.startswith("a frame"):
                async with page.expect_event("frameattached") as attached:
                    await env.manager.element_ids.evaluate(page, script, origin)
                await (await attached.value).wait_for_load_state()
            elif step == "a popup":
                async with page.context.expect_page() as opened:
                    await env.manager.element_ids.evaluate(page, script, origin)
                await (await opened.value).wait_for_load_state()
            else:
                await env.manager.element_ids.evaluate(page, script, origin)

        for step in WRITES:
            await write(step)
            await renderer.read(step)
        # A context of the test's own: the session's refuses a data: address.
        context = await _SHARED["browser"].new_context()
        env.contexts.append(context)
        await (await context.new_page()).goto(TAB_AT)
        await renderer.read("a tab at a data: address")
        made = await renderer.browser.send("Target.createTarget", {"url": TARGET_AT})
        await _listed_at(renderer.browser, made["targetId"], TARGET_AT)
        await renderer.read("a target made by Target.createTarget")
        await renderer.browser.send("Target.closeTarget", {"targetId": made["targetId"]})

    read = {(name, value): step for (_, name, value), step in renderer.markup.items()}
    assert {item: read.get(item) for item in READ} == READ
    assert {url for url, name, _ in renderer.markup if name == "onclick"} == {
        f"{other_site}/frame",
        f"{env.origin}/frame",
    }
    assert renderer.addresses == {TAB_AT: "a tab at a data: address", TARGET_AT: "a target made by Target.createTarget"}


async def _listed_at(browser: Any, target: str, url: str) -> None:
    """Wait until Chromium lists `target` at `url`."""
    deadline = asyncio.get_running_loop().time() + TARGET_LISTED_SECONDS
    while not any(
        info["targetId"] == target and info["url"] == url
        for info in (await browser.send("Target.getTargets"))["targetInfos"]
    ):
        assert asyncio.get_running_loop().time() < deadline, f"Chromium does not list {target} at {url}"
        await asyncio.sleep(LISTED_POLL_SECONDS)


def _parsed(script: str, context: int, aux: dict[str, Any] | None = None) -> dict[str, Any]:
    event = {"scriptId": script, "hash": f"hash of {script}", "executionContextId": context}
    return {"method": "Debugger.scriptParsed", "params": event | ({"executionContextAuxData": aux} if aux else {})}


class _OnePage:
    """A browser session of one page, which answers each call sent on to it at once. As DevTools is enabled it
    announces a default context, an isolated one, and four scripts; one of them, as its source is read, announces a
    fifth. The source of one is gone."""

    SOURCES = {"1": "first", "2": "second", "3": "third", "4": "fourth"}

    def __init__(self) -> None:
        self.handlers: dict[str, Any] = {}

    def on(self, event: str, handler: Any) -> None:
        self.handlers[event] = handler

    async def send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if method == "Target.getTargets":
            return {"targetInfos": [{"targetId": "T", "type": "page", "url": "http://127.0.0.1/"}]}
        if method == "Target.attachToTarget":
            return {"sessionId": "S"}
        if method == "Target.sendMessageToTarget":
            asyncio.get_running_loop().call_soon(self._answer, json.loads((params or {})["message"]))
        return {}

    def _tell(self, message: dict[str, Any]) -> None:
        self.handlers["Target.receivedMessageFromTarget"]({"sessionId": "S", "message": json.dumps(message)})

    def _answer(self, call: dict[str, Any]) -> None:
        answer: dict[str, Any] = {"id": call["id"], "result": {}}
        if call["method"] == "Runtime.enable":
            for context, default in ((1, True), (2, False)):
                aux = {"isDefault": default, "frameId": "F"}
                self._tell(
                    {
                        "method": "Runtime.executionContextCreated",
                        "params": {"context": {"id": context, "auxData": aux, "name": ""}},
                    }
                )
        if call["method"] == "Debugger.enable":
            for event in (_parsed("1", 1, {"isDefault": True}), _parsed("3", 2), _parsed("4", 9), _parsed("5", 1)):
                self._tell(event)
        if call["method"] == "Debugger.getScriptSource":
            script = call["params"]["scriptId"]
            if script == "1":
                self._tell(_parsed("2", 1))
            if script in self.SOURCES:
                answer["result"] = {"scriptSource": self.SOURCES[script]}
            else:
                answer = {"id": call["id"], "error": {"message": f"No script for id: {script}"}}
        if call["method"] == "DOM.getDocument":
            answer["result"] = {"root": {"nodeName": "#document", "documentURL": "http://127.0.0.1/", "children": []}}
        self._tell(answer)


async def test_a_script_announced_while_the_renderer_reads_is_read_and_placed_by_its_context() -> None:
    """A script announced as another's source is read is taken in by the same read. A script whose event names no
    context's aux data is placed by the context announced for it, and counts as compiled in a default context where
    none was. A source gone before it was read is told apart, by Chromium's hash of it."""
    renderer = Renderer(_OnePage())
    await renderer.listen()

    await renderer.read("the page's first step")

    assert renderer.in_default() == (["first", "fourth", "second"], ["hash of 5"])


# What Playwright compiles in a default context to evaluate there what it was sent, and for any element it keeps a
# handle of: the function it calls a script through, a handle's preview, and its two bundles (`playwrights_bundle`).
PLAYWRIGHT_EVALUATING = {
    "((utilityScript, ...args) => utilityScript.evaluate(...args))",
    '(injected, e) => "JSHandle@" + injected.previewNode(e)',
}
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
# The actions a decision names that execute_decision runs on a page: all but the two that hand the session back.
PAGE_ACTIONS = set(get_args(ActionName)) - {"request_human_takeover", "done"}


def _shown(text: str) -> str:
    return " ".join(text.split())[:200]


@pytest.mark.parametrize("tracing", [False, True], ids=["as a session is set up", "with ENABLE_TRACING on"])
async def test_every_script_an_action_compiles_in_a_pages_default_context_is_accounted_for(
    tmp_path: Path, tracing: bool
) -> None:
    """Each action of PAGE_ACTIONS is driven, by selector and by element_id where it takes either, beside observe, a
    screenshot, a drag and find_elements. Each script the renderer is told was compiled in a frame's default
    context is then one of: the served page's own; the text of a run
    the recorder kept; what Playwright compiles to evaluate such a run, and for any element it keeps a handle of; and
    what Playwright compiles of its own for a run of a kind the recorder kept and SITES lists (a trace started with
    snapshots, a file handed to an element's handle). After each step, each handler attribute, script element,
    `srcdoc` and script address the open documents hold is the served pages' own, and no target was opened at a
    data: or javascript: address. Anything else is named,
    with the step after which it was read. The recorder reads the messages Playwright's client sends, and
    tests/_page_script_worlds.py the source: this reads neither, only what the browser ran and holds."""
    async with (
        browser_env(tmp_path, {"/": PAGE, "/results": RESULTS}) as env,
        listening(_SHARED["browser"]) as renderer,
    ):
        manager = env.manager
        manager.settings.enable_tracing = tracing
        session_id = await env.create("/")
        await renderer.read("the session's creation")
        (Path(manager.settings.upload_root) / "report.txt").write_text("quarterly", encoding="utf-8")
        gateway = McpToolGateway(manager=manager, orchestrator=SimpleNamespace(), job_queue=SimpleNamespace())
        decision = BrowserActionDecision(action="click", reason="closes it", risk_category="read", selector="#close")

        async def by_element_id(act: Any, label: str, **more: Any) -> None:
            await act(session_id, element_id=(await env.element(session_id, label))["element_id"], **more)

        steps = {
            **{
                f"observe {preset}": lambda preset=preset: manager.observe(session_id, preset=preset)
                for preset in PRESETS
            },
            "click #close": lambda: manager.click(session_id, selector="#close"),
            "click Close by element_id": lambda: by_element_id(manager.click, "Close"),
            "click at a point": lambda: manager.click(session_id, x=30, y=30),
            "click by a decision": lambda: manager.execute_decision(session_id, decision),
            "type into Query by element_id": lambda: by_element_id(manager.type, "Query", text="boots"),
            "type into [name=q]": lambda: manager.type(session_id, selector="[name=q]", text="shoes"),
            # Under a cover: focused by a script.
            "type into Under by element_id": lambda: by_element_id(manager.type, "Under", text="socks"),
            "hover #menu": lambda: manager.hover(session_id, selector="#menu"),
            "hover Menu by element_id": lambda: by_element_id(manager.hover, "Menu"),
            "select_option in #size": lambda: manager.select_option(session_id, selector="#size", value="l"),
            "select_option in Size by element_id": lambda: by_element_id(manager.select_option, "Size", value="s"),
            "upload to #file": lambda: manager.upload(
                session_id, file_path="report.txt", approved=False, selector="#file"
            ),
            "upload to Attachment by element_id": lambda: by_element_id(
                manager.upload, "Attachment", file_path="report.txt", approved=False
            ),
            "drag #from to #to": lambda: drag_drop(
                manager, DragDropInput(session_id=session_id, source_selector="#from", target_selector="#to")
            ),
            "press Tab": lambda: manager.press(session_id, "Tab"),
            "scroll": lambda: manager.scroll(session_id, 0, 200),
            "wait": lambda: manager.wait(session_id, 50),
            "screenshot": lambda: manager.capture_screenshot(session_id),
            "find elements": lambda: gateway._find_elements(
                FindElementsInput(session_id=session_id, selector="button")
            ),
            "navigate to /results": lambda: manager.navigate(session_id, f"{env.origin}/results"),
            "go_back": lambda: manager.go_back(session_id),
            "go_forward": lambda: manager.go_forward(session_id),
            "reload": lambda: manager.reload(session_id),
        }
        assert PAGE_ACTIONS <= {step.split()[0] for step in steps}
        for step, act in steps.items():
            await act()
            await renderer.read(step)
        runs = list(recorder.runs)

    compiled, gone = renderer.in_default()
    sent = {run.script.strip() for run in runs if run.world == PAGES_WORLD}  # as Playwright evaluates it
    kinds = {run.kind for run in runs}
    snapshots = [source for source in compiled if PLAYWRIGHT_SNAPSHOTS.fullmatch(source)]
    unaccounted = [
        source
        for source in compiled
        if not (
            source in PAGES_OWN
            or source in sent
            or source in PLAYWRIGHT_EVALUATING
            or playwrights_bundle(source)
            or any(kind in kinds and form.fullmatch(source) for kind, form in PLAYWRIGHTS_OWN.items())
        )
    ]
    known = {hashlib.sha256(text.encode()).hexdigest() for text in (*PAGES_OWN, *sent, *PLAYWRIGHT_EVALUATING)}
    problems = [
        *(f"compiled, neither the page's own nor a run the recorder kept: {_shown(source)}" for source in unaccounted),
        *(f"compiled, its source gone before it was read, with the hash of no text accounted for: {hashed}"
          for hashed in gone if hashed not in known),
        *(f"after {step}: {url} holds {name}={_shown(value)!r}, which no served page holds"
          for (url, name, value), step in renderer.markup.items() if (name, value) not in SERVED),
        *(f"after {step}: a target was opened at {_shown(url)}" for url, step in renderer.addresses.items()),
    ]  # fmt: skip
    assert not problems, (
        "Chromium compiled in a frame's default context, or a document holds, what the served pages and the "
        "recorder's runs do not account for:\n  " + "\n  ".join(dict.fromkeys(problems))
    )
    # What was looked at: the page's own scripts and markup, the script of a run the controller's code asked for,
    # the snapshots only of a trace, and the focus script of the field under a cover.
    assert PAGES_OWN <= set(compiled) and CHALLENGE_PROBE_SCRIPT in compiled
    assert SERVED <= {(name, value) for _, name, value in renderer.markup}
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
