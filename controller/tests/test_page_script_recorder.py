"""tests/_page_script_recorder.py, without a browser: who it says asked, the world it reads from a DevTools message,
what it judges unlisted, and the report it fails.

tests/test_page_script_worlds_chromium.py holds the same against real Chromium. The report's hook runs in a pytest
child on a small tree of its own, as in tests/test_real_browser_shards.py.
"""

from __future__ import annotations

import ast
import asyncio
import inspect
import json
import re
import sys
import types
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, create_autospec

import pytest
from playwright._impl._protocol import COMMANDS
from playwright._impl.connection import Connection
from playwright.async_api import BrowserContext, CDPSession, ElementHandle, Frame, JSHandle, Locator, Page, _generated
from playwright.async_api._generated import AsyncBase

from app.browser import prefetch
from app.browser.element_world import WORLD_NAME
from app.browser.services.bot_challenge import CHALLENGE_PROBE_SCRIPT, BrowserBotChallengeService
from app.routes import system
from tests import _page_script_recorder as recorder
from tests import _page_script_worlds as worlds
from tests._page_script_recorder import CONTROLLERS_WORLD, PAGES_WORLD, Caller, Run
from tests.test_chromium_requirement import _child, _pytest_on

THIS = Path(__file__).name
ACTIONS = "browser/services/actions.py"
CHALLENGE = "browser/services/bot_challenge.py"


@pytest.fixture
def kept(monkeypatch: pytest.MonkeyPatch) -> list[Run]:
    """The recorder's runs and the worlds it knows, empty for one test and put back after it."""
    runs: list[Run] = []
    monkeypatch.setattr(recorder, "runs", runs)
    monkeypatch.setattr(recorder, "_unread", [])
    monkeypatch.setattr(recorder, "_CONTROLLERS_WORLDS", set())
    return runs


@pytest.mark.parametrize(
    ("api", "method"),
    [
        (Page, "evaluate"),
        (Frame, "evaluate"),
        (Locator, "evaluate"),
        (ElementHandle, "evaluate"),
        (JSHandle, "evaluate"),
        (BrowserContext, "add_init_script"),
        (CDPSession, "send"),
    ],
)
def test_each_call_of_the_async_api_notes_its_caller_and_reads_as_a_coroutine_function(api: type, method: str) -> None:
    """A wrapped method reads as a coroutine function to unittest.mock (which asks asyncio on Python 3.11 and
    inspect on 3.14, the two CI runs), so a mock made from its class is awaited as before."""
    wrapped = getattr(api, method)

    # The wrapper itself is a plain function: it notes its caller as it is called, not as it is first awaited.
    assert inspect.iscoroutinefunction(wrapped.__wrapped__) and not wrapped.__code__.co_flags & inspect.CO_COROUTINE
    assert isinstance(getattr(create_autospec(api, instance=True), method), AsyncMock)


def test_the_harness_installs_the_recorder_once() -> None:
    """As tests/_chromium.py is imported; installing again wraps nothing twice."""
    wrapped = Page.evaluate

    assert recorder.not_installed is None
    assert Connection.send_message_to_server.__records_scripts__ is True
    recorder.install()
    assert Page.evaluate is wrapped


class _Api:
    async def asked_by(self) -> Any:
        await asyncio.sleep(0)
        return recorder._CALLER.get()


_asked_by = recorder.noting_its_caller(_Api.asked_by)


def _asks(api: _Api) -> Any:
    """Make the call, and leave the awaiting of it to the caller."""
    return _asked_by(api)


async def test_the_caller_is_whoever_made_the_call_in_whichever_task_it_is_awaited() -> None:
    api = _Api()

    callers = [
        await _asks(api),
        await asyncio.ensure_future(_asks(api)),
        *(await asyncio.gather(_asks(api), _asks(api))),
        await asyncio.wait_for(_asks(api), timeout=5),
    ]

    assert [(caller.path, caller.function, caller.in_app) for caller in callers] == [(THIS, "_asks", False)] * 5
    # And nothing is left set for the code that awaited them.
    assert recorder._CALLER.get() is recorder._NOBODY_ASKED


class _Answers:
    """A page that answers at once, and notes the code that asked."""

    url = "http://localhost/"

    def __init__(self) -> None:
        self.asked: list[Caller | None] = []

    def evaluate(self, script: str) -> Any:
        self.asked.append(recorder.calling_code(sys._getframe(1)))
        return self._answer()

    @staticmethod
    async def _answer() -> dict[str, Any]:
        return {}


async def test_code_under_app_is_named_by_its_module_its_function_and_the_line_of_the_call() -> None:
    """As the table names it: the reader finds the same call in the same function, on the same line."""
    page = _Answers()

    assert await BrowserBotChallengeService().check(types.SimpleNamespace(page=page)) is None

    [use] = [use for use in worlds.found()[0] if (use.path, use.use) == (CHALLENGE, "session.page.evaluate")]
    assert page.asked == [Caller(CHALLENGE, use.function, use.line, True)]


def _compiled(code: types.CodeType) -> set[str]:
    """The name of every code object inside `code`, but the functions Python 3.14 makes of a module's, a class's and
    a function's annotations (`__annotate__`), which the source does not hold."""
    names: set[str] = set()
    for constant in code.co_consts:
        if isinstance(constant, types.CodeType) and constant.co_name != "__annotate__":
            names.add(recorder.function_of(constant))
            names |= _compiled(constant)
    return names


def test_every_function_under_app_has_one_name_for_the_recorder_and_the_table() -> None:
    """The recorder names a function by its code object, the reader by its place in the source: for every class and
    function of every module under app/ the two are the same name, so a run finds the entries of its function."""
    for path in sorted(worlds.APP.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        module = worlds._Module(path.name, tree)
        read = {
            f"{module.function_of(node)}.{node.name}".removeprefix(f"{worlds.MODULE_LEVEL}.")
            for node in ast.walk(tree)
            if isinstance(node, worlds._NAMED_SCOPES)
        }

        assert _compiled(compile(tree, str(path), "exec")) - {worlds.MODULE_LEVEL} == read, path


async def test_a_devtools_call_is_in_the_controllers_world_only_by_chromiums_own_answer(kept: list[Run]) -> None:
    """The context a call names counts as the controller's world once Chromium has answered
    Page.createIsolatedWorld with it, for the controller's world name, on the session the call is sent on."""
    call = {"functionDeclaration": "() => 1", "executionContextId": 7}
    answer = asyncio.get_running_loop().create_future()
    another = asyncio.get_running_loop().create_future()
    refused = asyncio.get_running_loop().create_future()

    recorder.note_devtools("session", "Page.createIsolatedWorld", {"frameId": "F", "worldName": WORLD_NAME}, answer)
    recorder.note_devtools("session", "Runtime.callFunctionOn", call, None)  # asked before the answer
    answer.set_result({"result": {"executionContextId": 7}})
    another.set_result({"result": {"executionContextId": 8}})
    refused.set_exception(RuntimeError("no frame"))
    recorder.note_devtools("session", "Page.createIsolatedWorld", {"frameId": "F", "worldName": "another"}, another)
    recorder.note_devtools("session", "Page.createIsolatedWorld", {"frameId": "G", "worldName": WORLD_NAME}, refused)
    await asyncio.sleep(0)
    recorder.note_devtools("session", "Runtime.callFunctionOn", call, None)
    recorder.note_devtools("session", "Runtime.evaluate", {"expression": "1", "contextId": 7}, None)
    recorder.note_devtools("another session", "Runtime.callFunctionOn", call, None)
    recorder.note_devtools("session", "Runtime.callFunctionOn", {**call, "executionContextId": 8}, None)
    recorder.note_devtools("session", "Runtime.evaluate", {"expression": "1"}, None)
    recorder.note_devtools("session", "Runtime.evaluate", {"expression": "1", "uniqueContextId": 7}, None)
    recorder.note_devtools(
        "session", "Runtime.callFunctionOn", {"functionDeclaration": "() => 1", "objectId": "1.7.1"}, None
    )

    assert [run.world for run in kept] == [PAGES_WORLD, CONTROLLERS_WORLD, CONTROLLERS_WORLD, *[PAGES_WORLD] * 5]
    assert kept[1].told_by == (
        f"it names execution context 7, which Chromium answered Page.createIsolatedWorld({WORLD_NAME!r}) with on "
        "this session"
    )
    assert [run.message for run in kept[:3]] == ["CDPSession.send Runtime.callFunctionOn"] * 2 + [
        "CDPSession.send Runtime.evaluate"
    ]
    # Each is put down to this test: nothing else is on the stack.
    assert {(run.caller.path, run.caller.in_app) for run in kept} == {(THIS, False)}


async def test_every_world_chromium_answered_with_on_a_session_is_the_controllers(kept: list[Run]) -> None:
    """Two reads of one frame overlap: each asks for the world, and the first calls with its own answer after the
    second's has come."""
    call = {"functionDeclaration": "() => 1"}
    first = asyncio.get_running_loop().create_future()
    second = asyncio.get_running_loop().create_future()

    recorder.note_devtools("session", "Page.createIsolatedWorld", {"frameId": "F", "worldName": WORLD_NAME}, first)
    recorder.note_devtools("session", "Page.createIsolatedWorld", {"frameId": "F", "worldName": WORLD_NAME}, second)
    first.set_result({"result": {"executionContextId": 7}})
    second.set_result({"result": {"executionContextId": 9}})
    await asyncio.sleep(0)
    recorder.note_devtools("session", "Runtime.callFunctionOn", {**call, "executionContextId": 7}, None)
    recorder.note_devtools("session", "Runtime.callFunctionOn", {**call, "executionContextId": 9}, None)

    assert [run.world for run in kept] == [CONTROLLERS_WORLD, CONTROLLERS_WORLD]


async def test_a_context_is_read_from_the_parameter_its_own_method_takes(kept: list[Run]) -> None:
    """Runtime.evaluate names its context by contextId; Runtime.callFunctionOn, Runtime.compileScript and
    Runtime.runScript by executionContextId. A context under another method's parameter is not where the call runs
    (tests/test_page_script_worlds_chromium.py holds that against Chromium), and a method with no entry counts as
    the page's world whatever it names."""
    answer = asyncio.get_running_loop().create_future()
    recorder.note_devtools("session", "Page.createIsolatedWorld", {"frameId": "F", "worldName": WORLD_NAME}, answer)
    answer.set_result({"result": {"executionContextId": 7}})
    await asyncio.sleep(0)

    recorder.note_devtools("session", "Runtime.evaluate", {"expression": "1", "contextId": 7}, None)
    recorder.note_devtools("session", "Runtime.compileScript", {"expression": "1", "executionContextId": 7}, None)
    recorder.note_devtools("session", "Runtime.runScript", {"scriptId": "1", "executionContextId": 7}, None)
    recorder.note_devtools("session", "Runtime.evaluate", {"expression": "1", "executionContextId": 7}, None)
    recorder.note_devtools("session", "Runtime.callFunctionOn", {"functionDeclaration": "1", "contextId": 7}, None)
    recorder.note_devtools("session", "Runtime.compileScript", {"expression": "1", "contextId": 7}, None)

    assert [run.world for run in kept] == [*[CONTROLLERS_WORLD] * 3, *[PAGES_WORLD] * 3]


async def test_a_world_chromium_reports_ended_is_no_longer_the_controllers(kept: list[Run]) -> None:
    """A context Chromium reports destroyed, or every context of a session it reports cleared: a later call that
    names it on that session counts as the page's world."""
    for context in (7, 8, 9):
        answer = asyncio.get_running_loop().create_future()
        recorder.note_devtools("session", "Page.createIsolatedWorld", {"worldName": WORLD_NAME}, answer)
        answer.set_result({"result": {"executionContextId": context}})
    await asyncio.sleep(0)

    recorder.note_event("session", "Runtime.executionContextDestroyed", {"executionContextId": 7})
    for context in (7, 8):
        recorder.note_devtools("session", "Runtime.callFunctionOn", {"executionContextId": context}, None)
    recorder.note_event("session", "Runtime.executionContextsCleared", {})
    recorder.note_devtools("session", "Runtime.callFunctionOn", {"executionContextId": 9}, None)

    assert [run.world for run in kept] == [PAGES_WORLD, CONTROLLERS_WORLD, PAGES_WORLD]


def test_a_devtools_message_sent_on_to_another_target_is_read_as_the_message_it_carries(kept: list[Run]) -> None:
    carried = {"id": 1, "method": "Runtime.evaluate", "params": {"expression": "document.title"}}
    sent_on = {"sessionId": "S", "message": json.dumps(carried)}

    recorder.note_devtools("session", "Target.sendMessageToTarget", sent_on, None)
    recorder.note_devtools("session", "Target.sendMessageToTarget", {"sessionId": "S", "message": '{"id": 2}'}, None)

    assert [(run.message, run.script, run.world) for run in kept] == [
        ("CDPSession.send Runtime.evaluate", "document.title", PAGES_WORLD)
    ]


CHECK = Caller(CHALLENGE, "BrowserBotChallengeService.check", 1, True)
CLICK = Caller(ACTIONS, "BrowserActionService.click", 1, True)
SETTINGS_TAB = Caller("browser/prefetch.py", "_set_pref.evaluate", 1, True)


def _run(
    caller: Caller | None,
    script: str = "() => 1",
    world: str = PAGES_WORLD,
    message: str = "Locator.evaluateExpression",
) -> Run:
    return Run(caller, message, script, world, "what Playwright evaluates")


@pytest.mark.parametrize(
    "run",
    [
        pytest.param(_run(CHECK, CHALLENGE_PROBE_SCRIPT), id="the script the table holds for the function"),
        pytest.param(_run(CLICK, world=CONTROLLERS_WORLD), id="any script in the controller's world"),
        pytest.param(_run(Caller("tool_gateway/gateway.py", "McpToolGateway._eval_js", 1, True)), id="a caller's own"),
        pytest.param(_run(Caller(THIS, "test_of_its_own", 1, False)), id="a test's own"),
    ],
)
def test_a_run_the_table_holds_is_not_unlisted(kept: list[Run], run: Run) -> None:
    kept.append(run)

    assert recorder.unlisted() == []


@pytest.mark.parametrize(
    ("run", "said"),
    [
        pytest.param(
            _run(CHECK),
            r"app/browser/services/bot_challenge\.py:1 in BrowserBotChallengeService\.check ran a script outside the "
            r"controller's world that tests/_page_script_worlds\.py does not hold for that function "
            r"\(Locator\.evaluateExpression; what Playwright evaluates\): \(\) => 1",
            id="another script in a function the table holds one for",
        ),
        pytest.param(_run(CLICK), r"app/\S+:1 in BrowserActionService\.click ran .*", id="a function with no entry"),
        pytest.param(
            _run(Caller("browser/element_world.py", "PageWorld._call", 1, True)),
            r"app/browser/element_world\.py:1 in PageWorld\._call ran .*",
            id="a function listed in the controller's world alone",
        ),
        pytest.param(
            _run(None),
            r"a script was sent with no calling code on record \(Locator\.evaluateExpression\): \(\) => 1",
            id="no caller on record",
        ),
    ],
)
def test_a_run_the_table_does_not_hold_is_unlisted_once(kept: list[Run], run: Run, said: str) -> None:
    kept.extend([run, run])

    [line] = recorder.unlisted()
    assert re.fullmatch(said, line), line
    assert recorder.take_unlisted() == [line] and kept == [] and recorder.unlisted() == []


def test_a_page_of_the_controllers_own_is_sent_only_the_texts_the_table_pins(kept: list[Run]) -> None:
    """The settings tab is sent three expressions, by a DevTools Runtime.evaluate; the deep-health probe's page is
    written one markup. Nothing else goes to either."""
    sent = "CDPSession.send Runtime.evaluate"
    probe = Caller("routes/system.py", "_render_fixture", 1, True)
    kept.extend(_run(SETTINGS_TAB, text, message=sent) for text in (prefetch._READY, prefetch._GET, prefetch._SET))
    kept.append(_run(probe, system._DEEP_HEALTH_HTML, message="Page.setContent"))
    assert recorder.take_unlisted() == []

    kept.append(_run(SETTINGS_TAB, prefetch._SET.replace(str(prefetch.PREFETCH_OFF), "0"), message=sent))
    kept.append(_run(SETTINGS_TAB, prefetch._READY, message="Page.evaluateExpression"))
    kept.append(_run(Caller("browser/prefetch.py", "_set_pref", 1, True), prefetch._READY))
    kept.append(_run(probe, "<main></main>", message="Page.setContent"))

    assert len(recorder.take_unlisted()) == 4


def test_a_listed_script_sent_by_another_kind_of_message_is_unlisted(kept: list[Run]) -> None:
    """The table holds the challenge probe as a script the function evaluates: not as an init script."""
    kept.append(_run(CHECK, CHALLENGE_PROBE_SCRIPT, message="Frame.evaluateExpression"))
    assert recorder.take_unlisted() == []

    kept.append(_run(CHECK, CHALLENGE_PROBE_SCRIPT, message="Page.addInitScript"))

    assert len(recorder.take_unlisted()) == 1


def _the_app_sends(method: str, params: dict[str, Any]) -> None:
    token = recorder._CALLER.set(CLICK)
    try:
        recorder.note_devtools("session", method, params, None)
    finally:
        recorder._CALLER.reset(token)


def test_a_devtools_method_that_can_carry_script_or_markup_is_recorded(kept: list[Run]) -> None:
    _the_app_sends("Page.reload", {"ignoreCache": True})
    assert kept == []

    _the_app_sends("Page.reload", {"scriptToEvaluateOnLoad": "window.ready = true"})
    _the_app_sends("DOM.setOuterHTML", {"nodeId": 5, "outerHTML": "<img src=x onerror=1>"})
    _the_app_sends("DOM.setAttributeValue", {"nodeId": 5, "name": "onclick", "value": "1"})
    _the_app_sends("DOM.setAttributesAsText", {"nodeId": 5, "text": 'onclick="1"'})
    _the_app_sends("Debugger.setBreakpointByUrl", {"lineNumber": 1, "url": "x", "condition": "window.ready = true"})
    _the_app_sends("Debugger.setScriptSource", {"scriptId": "1", "scriptSource": "window.ready = true"})
    _the_app_sends("Fetch.fulfillRequest", {"requestId": "1", "responseCode": 200, "body": "PG1haW4+"})
    _the_app_sends("Target.exposeDevToolsProtocol", {"targetId": "T", "bindingName": "cdp"})

    assert [(run.message.removeprefix("CDPSession.send "), run.script, run.world) for run in kept] == [
        ("Page.reload", "window.ready = true", PAGES_WORLD),
        ("DOM.setOuterHTML", "<img src=x onerror=1>", PAGES_WORLD),
        ("DOM.setAttributeValue", "1", PAGES_WORLD),
        ("DOM.setAttributesAsText", 'onclick="1"', PAGES_WORLD),
        ("Debugger.setBreakpointByUrl", "window.ready = true", PAGES_WORLD),
        ("Debugger.setScriptSource", "window.ready = true", PAGES_WORLD),
        ("Fetch.fulfillRequest", "PG1haW4+", PAGES_WORLD),
        ("Target.exposeDevToolsProtocol", "cdp", PAGES_WORLD),
    ]
    assert len(recorder.take_unlisted()) == 8


@pytest.mark.parametrize(
    "address",
    [
        "data:text/html,<b onclick=1>b</b>",
        "  DATA: text/html;base64,PGI+",
        "data:image/svg+xml,<svg/>",
        "java\tscript:void 0",
    ],
)
def test_an_address_that_holds_a_document_or_a_script_is_a_run_by_each_message_that_carries_one(
    kept: list[Run], address: str
) -> None:
    """A DevTools Page.navigate or Target.createTarget, and Playwright's goto, are read alike: an address of a page
    is no run, and one that holds a document or a script of its own is one, judged as any other."""
    frame = types.SimpleNamespace(_type="Frame", _guid="frame")
    token = recorder._CALLER.set(CLICK)
    try:
        for url in ("http://127.0.0.1/", address):
            recorder.note_devtools("session", "Page.navigate", {"url": url}, None)
            recorder.note_devtools("session", "Target.createTarget", {"url": url}, None)
            recorder._note(frame, "goto", {"url": url}, None)
    finally:
        recorder._CALLER.reset(token)

    assert [(run.message, run.script, run.world) for run in kept] == [
        ("CDPSession.send Page.navigate", address, PAGES_WORLD),
        ("CDPSession.send Target.createTarget", address, PAGES_WORLD),
        ("Frame.goto", address, PAGES_WORLD),
    ]
    assert len(recorder.take_unlisted()) == 3


def test_a_devtools_method_the_recorder_has_no_reading_of_is_reported_when_app_code_sends_it(kept: list[Run]) -> None:
    """The recorder reads the methods it knows carry script, and knows by name the others app/ sends. Any other
    method from a module under app/ is reported, so that it is read before it is relied on."""
    _the_app_sends("DOM.getDocument", {})
    assert recorder.take_unlisted() == []

    _the_app_sends("Emulation.setScriptExecutionDisabled", {"value": False})
    recorder.note_devtools("session", "Emulation.setScriptExecutionDisabled", {"value": False}, None)  # a test's own

    [line] = recorder.take_unlisted()
    assert re.fullmatch(
        r"app/browser/services/actions\.py:1 in BrowserActionService\.click sent a DevTools method "
        r"tests/_page_script_recorder\.py has no reading of: Emulation\.setScriptExecutionDisabled.*",
        line,
    ), line


async def test_the_coroutine_of_a_wrapped_call_keeps_the_calls_own_name() -> None:
    made = _asks(_Api())

    assert (made.__name__, made.__qualname__) == ("asked_by", "_Api.asked_by")
    await made


def test_a_frame_of_generated_code_is_placed_nowhere(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its file name is no path: `<string>`, `<frozen ...>`. Read from the tests' own folder, it must not be taken
    for a file there."""
    monkeypatch.chdir(Path(__file__).parent)

    assert recorder._place("<generated by a test>") is None


def test_a_recorder_that_cannot_be_installed_says_why_and_stops_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Playwright without what the recorder wraps: the reason is kept for the real-browser tests to fail
    by, and nothing is raised as the harness is imported."""
    monkeypatch.setattr(recorder, "not_installed", None, raising=False)
    monkeypatch.delattr(Connection, "send_message_to_server")

    recorder.install()

    assert "send_message_to_server" in recorder.not_installed


def test_a_recorder_that_fails_partway_leaves_playwright_as_it_found_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each method it wrapped before the failure is put back, so that a later install wraps each once."""
    generated = [api for api in vars(_generated).values() if isinstance(api, type) and issubclass(api, AsyncBase)]
    before = {api: dict(vars(api)) for api in generated}
    connection = dict(vars(Connection))
    monkeypatch.setattr(recorder, "not_installed", None, raising=False)
    monkeypatch.setattr(Connection, "send_message_to_server", Connection.send_message_to_server.__wrapped__)
    monkeypatch.setattr(Connection, "dispatch", Connection.dispatch.__wrapped__)

    def refused(dispatch: Any) -> Any:
        raise RuntimeError("cannot wrap what the connection is told")

    monkeypatch.setattr(recorder, "hearing_what_it_is_told", refused)

    recorder.install()

    assert "cannot wrap what the connection is told" in recorder.not_installed
    assert {api: dict(vars(api)) for api in generated} == before
    assert Connection.send_message_to_server is connection["send_message_to_server"].__wrapped__


async def test_a_message_the_recorder_cannot_read_is_reported_and_sent_all_the_same(kept: list[Run]) -> None:
    """The recorder's own failure reaches the test and not the code that sent the message: an owner without the
    attribute the recorder reads its kind from, and an answer of a shape it does not know."""
    send = recorder.reading_what_it_sends(lambda connection, owner, method, params, options: f"sent {method}")
    answer = asyncio.get_running_loop().create_future()

    assert send(None, object(), "evaluateExpression", {"expression": "1"}, {}) == "sent evaluateExpression"
    recorder.note_devtools("session", "Page.createIsolatedWorld", {"frameId": "F", "worldName": WORLD_NAME}, answer)
    answer.set_result(["no", "mapping"])
    await asyncio.sleep(0)

    read, answered = recorder.take_unlisted()
    assert read.startswith("the recorder could not read a object.evaluateExpression message: AttributeError(")
    assert answered.startswith("the recorder could not read the answer to Page.createIsolatedWorld: AttributeError(")


def test_each_message_the_recorder_reads_is_one_of_playwrights_own() -> None:
    """By Playwright's own account of its protocol: each message is there, with the parameter the recorder reads."""
    for message, parameter in recorder.SCRIPT_MESSAGES.items():
        takes = [commands[message] for commands in COMMANDS.values() if message in commands]
        assert takes and all(parameter is None or parameter in parameters for parameters in takes), message
    for message, options in {**recorder.SCRIPT_OPTIONS, **recorder.ADDRESS_MESSAGES}.items():
        takes = [commands[message] for commands in COMMANDS.values() if message in commands]
        assert takes and all(option in parameters for parameters in takes for option in options), message


def test_the_reader_and_the_recorder_know_the_same_carriers() -> None:
    """A call the reader lists sends by a message the recorder reads, and the other way round; a DevTools method
    the recorder reads is one the reader finds in a string, by its name or by its parameter."""
    assert {kind for kinds in worlds.LISTED.values() for kind in kinds} == {
        *recorder.SCRIPT_MESSAGES,
        *recorder.SCRIPT_OPTIONS,
    }
    for method, parameter in {**worlds.DEVTOOLS_SCRIPTS, "Page.createIsolatedWorld": "worldName"}.items():
        assert worlds.SCRIPT_TEXTS.search(method) or worlds.SCRIPT_TEXTS.search(parameter), method
    assert worlds.DEVTOOLS_OPTIONAL <= worlds.DEVTOOLS_SCRIPTS.keys()
    assert not recorder.OTHER_DEVTOOLS_METHODS & worlds.DEVTOOLS_SCRIPTS.keys()


# What app/ names in the shape of a DevTools method and never sends: the events it listens for, and a file's name.
DEVTOOLS_EVENTS = {
    "Fetch.requestPaused",
    "Target.receivedMessageFromTarget",
    "Target.targetCreated",
    "Target.targetDestroyed",
    "Target.targetInfoChanged",
}
NOT_DEVTOOLS = {"SKILL.md"}


def test_every_devtools_method_app_names_is_one_the_recorder_has_a_reading_of() -> None:
    """The recorder reports a DevTools method it has no reading of when app code sends it under a real browser.
    Here, without one: every string under app/ in the shape of a method is a script carrier, a method listed as
    carrying none, or an event; and the list of those that carry none holds nothing app/ does not name."""
    shape = re.compile(r"[A-Z][A-Za-z]+\.[a-z][A-Za-z]+")
    named = {text for text in worlds.strings() if shape.fullmatch(text)} - NOT_DEVTOOLS

    assert named - worlds.DEVTOOLS_SCRIPTS.keys() - DEVTOOLS_EVENTS == recorder.OTHER_DEVTOOLS_METHODS


RUNS = """
import pytest

from tests import _page_script_recorder as recorder
from tests._page_script_recorder import PAGES_WORLD, Caller

CLICK = Caller("browser/services/actions.py", "BrowserActionService.click", 1, True)


def _the_app_runs(script, asked=CLICK):
    token = recorder._CALLER.set(asked)
    try:
        recorder.record("Locator.evaluateExpression", script, PAGES_WORLD, "what Playwright evaluates")
    finally:
        recorder._CALLER.reset(token)


@pytest.fixture
def one_in_setup():
    _the_app_runs("() => 'in setup'")


@pytest.fixture
def one_in_teardown():
    yield
    _the_app_runs("() => 'in teardown'")


def test_runs_one():
    _the_app_runs("() => 'in the test'")


def test_runs_none():
    pass


def test_runs_one_in_setup(one_in_setup):
    pass


def test_runs_one_in_teardown(one_in_teardown):
    pass


def test_runs_one_and_fails():
    _the_app_runs("() => 'in a test that fails'")
    raise AssertionError("its own failure")


@pytest.mark.xfail(reason="expected to fail")
def test_runs_one_and_fails_as_expected():
    _the_app_runs("() => 'in an expected failure'")
    raise AssertionError("as expected")


def test_runs_a_listed_one():
    from app.browser.services.bot_challenge import CHALLENGE_PROBE_SCRIPT

    check = Caller("browser/services/bot_challenge.py", "BrowserBotChallengeService.check", 1, True)
    _the_app_runs(CHALLENGE_PROBE_SCRIPT, check)
"""


def _counted(output: str) -> dict[str, int]:
    """pytest's last line, count by count: whatever else it counts (warnings) stands between them."""
    [summary] = re.findall(r"^=+ (.+) in [0-9.]+s", output, re.MULTILINE)
    return {name: int(count) for count, name in re.findall(r"(\d+) (\w+)", summary)}


def test_a_test_in_which_app_code_ran_an_unlisted_script_fails_in_the_phase_it_ran_in(tmp_path: Path) -> None:
    """In setup or teardown it is an error, in the test a failure, an expected failure included. A test that fails
    by itself keeps its failure, with the scripts listed beside it. The next test starts with nothing recorded."""
    (tmp_path / "test_runs.py").write_text(RUNS, encoding="utf-8")

    result = _child(
        _pytest_on(tmp_path, "-p", "tests._real_browser_shards", "-v"), chromium=sys.executable, required=None
    )
    output = result.stdout + result.stderr
    outcomes = dict(re.findall(r"test_runs\.py::(\w+) (PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)", result.stdout))

    assert result.returncode == pytest.ExitCode.TESTS_FAILED, output
    assert outcomes == {
        "test_runs_one": "FAILED",
        "test_runs_none": "PASSED",
        "test_runs_one_in_setup": "ERROR",
        "test_runs_one_in_teardown": "ERROR",
        "test_runs_one_and_fails": "FAILED",
        "test_runs_one_and_fails_as_expected": "FAILED",
        "test_runs_a_listed_one": "PASSED",
    }, output
    counted = _counted(output)
    assert (counted["failed"], counted["passed"], counted["errors"]) == (3, 3, 2), output
    for where in ("in setup", "in the test", "in teardown", "in a test that fails", "in an expected failure"):
        ran = (
            "app/browser/services/actions.py:1 in BrowserActionService.click ran a script outside the controller's "
            "world that tests/_page_script_worlds.py does not hold for that function (Locator.evaluateExpression; "
            f"what Playwright evaluates): () => '{where}'"
        )
        assert output.count(ran) == 1, where
    assert output.count(recorder.UNLISTED) == 5, output
    assert "AssertionError: its own failure" in output and "scripts outside the controller's world" in output


NOT_INSTALLED = """
from tests import _page_script_recorder as recorder
from tests._chromium import requires_chromium

recorder.not_installed = "the recorder could not wrap this Playwright"


@requires_chromium
def test_drives_a_browser():
    pass


def test_drives_none():
    pass
"""


def test_a_real_browser_test_fails_where_the_recorder_is_not_installed(tmp_path: Path) -> None:
    """Its scripts were not recorded, so it cannot pass; a test that drives no browser runs as before."""
    (tmp_path / "test_runs.py").write_text(NOT_INSTALLED, encoding="utf-8")

    result = _child(
        _pytest_on(tmp_path, "-p", "tests._real_browser_shards", "-v"), chromium=sys.executable, required=None
    )
    output = result.stdout + result.stderr
    outcomes = dict(re.findall(r"test_runs\.py::(\w+) (PASSED|FAILED|ERROR)", result.stdout))

    assert result.returncode == pytest.ExitCode.TESTS_FAILED, output
    assert outcomes == {"test_drives_a_browser": "ERROR", "test_drives_none": "PASSED"}, output
    assert _counted(output).get("passed") == 1 and "the recorder could not wrap this Playwright" in output, output
