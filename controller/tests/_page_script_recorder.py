"""What ran: each script the controller's own code sent to a browser through Playwright, with the code that asked for
it and the world it went to.

tests/_page_script_worlds.py reads the source for the places that can run a script in a page. This records the runs
themselves, wherever a test drives a real browser, at the two ends of Playwright's client (`install`): every
coroutine method of its async API notes the code that called it, and `Connection.send_message_to_server`, which
every message to the driver goes through, keeps each message its tables read as carrying a script as a Run. A run a
module under app/ asked for is judged against SITES (`judged`), and tests/_real_browser_shards.py fails the test it
ran in for one SITES does not hold.

tests/test_page_script_worlds_chromium.py holds its readings, and the scripts the controller's actions run, against
the renderer's own account of the scripts it compiles.

A wrapped call sends what it would have sent. It differs in one way: its arguments are bound as it is awaited, not
as it is made.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import json
import re
import sys
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.browser.element_world import WORLD_NAME
from tests import _page_script_worlds as worlds

PAGES_WORLD = "the page's world"
CONTROLLERS_WORLD = worlds.CONTROLLERS_WORLD

# Playwright's messages that carry a script, or markup that can hold one, or make Playwright run a script of its
# own in a page, each with the parameter that holds it: None for a message that is the script's whole cause.
SCRIPT_MESSAGES: dict[str, str | None] = {
    "evaluateExpression": "expression",
    "evaluateExpressionHandle": "expression",
    "evalOnSelector": "expression",
    "evalOnSelectorAll": "expression",
    "waitForFunction": "expression",
    "addInitScript": "source",
    "addScriptTag": "content",
    "addStyleTag": "content",
    "setContent": "html",
    "exposeBinding": "name",
    "registerSelectorEngine": "selectorEngine",
    "dispatchEvent": "type",
    "fulfill": "body",
    "harOpen": "file",
    "setWebSocketInterceptionPatterns": "patterns",
    "ownerFrame": None,
    **dict.fromkeys(worlds.ATTRIBUTES["clock"]),
}
# Messages that do so only by an option: a trace's snapshots of each document, and a context's selector engines
# and its service workers where they are blocked.
SCRIPT_OPTIONS = {
    "tracingStart": ("snapshotDom",),
    "newContext": ("serviceWorkers", "selectorEngines"),
    "launchPersistentContext": ("serviceWorkers", "selectorEngines"),
}
_OPTION_OFF = (None, False, "allow", [])
# The messages read for an address for a page or a target, each with its parameter: read as a run where the address
# holds a document or a script of its own (worlds.HTML_IN_AN_ADDRESS).
ADDRESS_MESSAGES = {"goto": ("url",)}
DEVTOOLS_ADDRESSES = {"Page.navigate": "url", "Target.createTarget": "url"}
_HTML_ADDRESS = re.compile(rf"[\x00-\x20]*(?:{worlds.HTML_IN_AN_ADDRESS})", re.IGNORECASE)
_AN_ADDRESS = "an address that holds a document or a script of its own runs it in the page's world"
# The other DevTools methods app/ sends, besides those of worlds.DEVTOOLS_SCRIPTS. A module under app/ that sends a
# method neither names is reported: a method is read here before it is relied on.
OTHER_DEVTOOLS_METHODS = frozenset(
    {
        "Accessibility.getFullAXTree",
        "Animation.getPlaybackRate",
        "CSS.disable",
        "CSS.enable",
        "CSS.getComputedStyleForNode",
        "CSS.getMatchedStylesForNode",
        "DOM.describeNode",
        "DOM.enable",
        "DOM.getAttributes",
        "DOM.getBoxModel",
        "DOM.getDocument",
        "DOM.querySelector",
        "Fetch.continueRequest",
        "Fetch.enable",
        "Fetch.failRequest",
        "Network.enable",
        "Network.setBypassServiceWorker",
        "Page.createIsolatedWorld",
        "Page.getFrameTree",
        "Page.getLayoutMetrics",
        "Performance.getMetrics",
        "Runtime.releaseObjectGroup",
        "Target.attachToTarget",
        "Target.closeTarget",
        "Target.createTarget",
        "Target.getTargetInfo",
        "Target.sendMessageToTarget",
        "Target.setDiscoverTargets",
    }
)
# The parameter by which a DevTools method names the execution context it runs its script in. Chromium passes over
# another method's, and runs the script in its target's default context.
_CONTEXT_PARAMETER = {
    "Runtime.evaluate": "contextId",
    "Runtime.callFunctionOn": "executionContextId",
    "Runtime.compileScript": "executionContextId",
    "Runtime.runScript": "executionContextId",
}

_TESTS = Path(__file__).resolve().parent
_OWN_FILE = __file__


@dataclass(frozen=True)
class Caller:
    """The code that called Playwright: a module under app/ (`in_app`, `path` from app/) or under tests/."""

    path: str
    function: str
    line: int
    in_app: bool

    def __str__(self) -> str:
        return f"{'app' if self.in_app else 'tests'}/{self.path}:{self.line} in {self.function}"


@dataclass(frozen=True)
class Run:
    """One script sent to a browser: who asked, the message, the script, and the world, with what told it."""

    caller: Caller | None
    message: str
    script: str
    world: str
    told_by: str

    @property
    def kind(self) -> str:
        """The message as SITES knows it: Playwright's without the object it was sent on, a DevTools method whole."""
        return self.message.rpartition(" " if " " in self.message else ".")[2]


_NOBODY_ASKED = object()
_CALLER: ContextVar[Any] = ContextVar("page_script_caller", default=_NOBODY_ASKED)
# (CDP session, execution context): every context Chromium answered Page.createIsolatedWorld(WORLD_NAME) with.
_CONTROLLERS_WORLDS: set[tuple[str, Any]] = set()

# The runs since the last take, and what the recorder itself could not read.
runs: list[Run] = []
_unread: list[str] = []
# Why `install` could not wrap this Playwright, where it could not.
not_installed: str | None = None


@functools.cache
def _place(filename: str) -> tuple[bool, str] | None:
    """Where a frame's file is: (in app/, its path from there), or None for a file under neither folder, for this
    one, and for the name of no file (`<string>`)."""
    if filename == _OWN_FILE or filename.startswith("<"):
        return None
    path = Path(filename).resolve()
    for in_app, root in ((True, worlds.APP), (False, _TESTS)):
        if path.is_relative_to(root):
            return in_app, path.relative_to(root).as_posix()
    return None


def function_of(code: Any) -> str:
    """A code object's function as tests/_page_script_worlds.py names it: its classes and functions, without the
    lambdas, comprehensions and `<locals>` between them."""
    names = [name for name in code.co_qualname.split(".") if not name.startswith("<")]
    return ".".join(names) or worlds.MODULE_LEVEL


def calling_code(frame: Any) -> Caller | None:
    """The nearest frame, from `frame` outwards, of a module under app/ or tests/."""
    while frame is not None:
        placed = _place(frame.f_code.co_filename)
        if placed is not None:
            return Caller(placed[1], function_of(frame.f_code), frame.f_lineno, placed[0])
        frame = frame.f_back
    return None


def noting_its_caller(method: Any) -> Any:
    """`method`, a coroutine function, as a function that notes who called it and keeps that for whatever the
    coroutine sends, in whichever task it is awaited: a coroutine is often awaited in another task than the one
    that made it (`asyncio.ensure_future`, `gather`), whose stack holds none of the code that asked. So the caller
    is kept in a context variable, set inside the coroutine as it starts, and every task it starts copies it."""

    @functools.wraps(method)
    def called(*args: Any, **kwargs: Any) -> Any:
        caller = calling_code(sys._getframe(1))

        async def run() -> Any:
            token = _CALLER.set(caller)
            try:
                return await method(*args, **kwargs)
            finally:
                # A coroutine closed from another context than it ran in (as its loop closes) cannot reset it.
                try:
                    _CALLER.reset(token)
                except ValueError:
                    pass

        # The coroutine is named as the method's own would be, for whoever names a task by it.
        run.__name__, run.__qualname__ = method.__name__, method.__qualname__
        return run()

    # A coroutine function to whoever asks (a mock made from the class, asyncio itself).
    if hasattr(inspect, "markcoroutinefunction"):
        inspect.markcoroutinefunction(called)
    else:  # Python 3.11: to asyncio and unittest.mock only, and not to inspect.iscoroutinefunction
        called._is_coroutine = asyncio.coroutines._is_coroutine  # type: ignore[attr-defined]
    return called


def install() -> None:
    """Wrap Playwright's async API and its connection, once for the process. A Playwright this cannot wrap stops no
    test that drives no browser: the reason is kept as `not_installed`, each real-browser test fails by it, and what
    was wrapped before the failure is put back."""
    global not_installed
    wrapped: list[tuple[type, str, Any]] = []

    def wrap(owner: type, name: str, wrapper: Any) -> None:
        original = vars(owner)[name]
        setattr(owner, name, wrapper(original))
        wrapped.append((owner, name, original))

    try:
        from playwright._impl.connection import Connection
        from playwright.async_api import _generated

        if getattr(Connection.send_message_to_server, "__records_scripts__", False):
            return
        for api_class in vars(_generated).values():
            if not (isinstance(api_class, type) and issubclass(api_class, _generated.AsyncBase)):
                continue
            for name, method in list(vars(api_class).items()):
                if not name.startswith("__") and inspect.iscoroutinefunction(method):
                    wrap(api_class, name, noting_its_caller)
        wrap(Connection, "send_message_to_server", reading_what_it_sends)
        wrap(Connection, "dispatch", hearing_what_it_is_told)
    except Exception as exc:
        for owner, name, original in reversed(wrapped):
            setattr(owner, name, original)
        not_installed = (
            f"tests/_page_script_recorder.py could not wrap this Playwright ({exc!r}), so the scripts a real-browser "
            "test sends are not recorded"
        )


def reading_what_it_sends(send: Any) -> Any:
    """`send`, the connection's send_message_to_server, as a function that also reads each message it has sent."""

    @functools.wraps(send)
    def send_message_to_server(self: Any, object: Any, method: str, params: Any, options: Any) -> Any:  # noqa: A002
        reply = send(self, object, method, params, options)
        try:
            _note(object, method, params, reply)
        except Exception as exc:  # the recorder's own failure: the test fails by it, and the send is left alone
            sent = f"{getattr(object, '_type', type(object).__name__)}.{method}"
            _unread.append(f"the recorder could not read a {sent} message: {exc!r}")
        return reply

    send_message_to_server.__records_scripts__ = True  # type: ignore[attr-defined]
    return send_message_to_server


def hearing_what_it_is_told(dispatch: Any) -> Any:
    """`dispatch`, the connection's, as a function that also reads each DevTools event a CDP session is told."""

    @functools.wraps(dispatch)
    def dispatching(self: Any, message: dict[str, Any]) -> None:
        dispatch(self, message)
        try:
            owner = self._objects.get(message.get("guid") or "")
            if message.get("method") == "event" and getattr(owner, "_type", None) == "CDPSession":
                told = message.get("params") or {}
                note_event(owner._guid, str(told.get("method")), told.get("params") or {})
        except Exception as exc:  # as in reading_what_it_sends
            _unread.append(f"the recorder could not read an event: {exc!r}")

    return dispatching


def _note(owner: Any, method: str, params: Any, reply: Any) -> None:
    params = params or {}
    if owner._type == "CDPSession" and method == "send":
        note_devtools(owner._guid, str(params.get("method")), params.get("params") or {}, reply)
        return
    if method in SCRIPT_MESSAGES:
        parameter = SCRIPT_MESSAGES[method]
        held = params if parameter is None else params.get(parameter)
        if held is None and method in ("addScriptTag", "addStyleTag"):
            held = params.get("url")
        if parameter == "selectorEngine" and isinstance(held, dict):
            held = held.get("source")
    elif method in SCRIPT_OPTIONS:
        held = {option: params[option] for option in SCRIPT_OPTIONS[method] if params.get(option) not in _OPTION_OFF}
        if not held:
            return
    elif method in ADDRESS_MESSAGES:
        for name in ADDRESS_MESSAGES[method]:
            if _holds_a_document(params.get(name)):
                record(f"{owner._type}.{method}", params[name], PAGES_WORLD, _AN_ADDRESS)
        return
    else:
        return
    record(f"{owner._type}.{method}", held, PAGES_WORLD, "what Playwright evaluates, it evaluates in the page's world")


def _holds_a_document(address: Any) -> bool:
    """Whether an address holds a document or a script of its own, read as a URL parser reads it."""
    return isinstance(address, str) and bool(_HTML_ADDRESS.match(re.sub(r"[\t\n\r]", "", address)))


def note_devtools(session: str, method: str, params: dict[str, Any], reply: Any) -> None:
    """Read one DevTools message sent on `session`, with the future of its reply where there is one."""
    if method == "Page.createIsolatedWorld":
        if reply is not None and params.get("worldName") == WORLD_NAME:

            def answered(done: Any) -> None:
                try:
                    if not done.cancelled() and done.exception() is None:
                        context = ((done.result() or {}).get("result") or {}).get("executionContextId")
                        if context is not None:
                            _CONTROLLERS_WORLDS.add((session, context))
                except Exception as exc:  # as above: no failure of the recorder's is left to the loop's handler
                    _unread.append(f"the recorder could not read the answer to Page.createIsolatedWorld: {exc!r}")

            reply.add_done_callback(answered)
    elif method == "Target.sendMessageToTarget":
        # A message sent on to a session of another target: read as the message it carries, whose reply comes as
        # an event, so nothing vouches for a world made that way.
        carried = json.loads(params.get("message") or "{}")
        inner = f"{session}/{params.get('sessionId') or params.get('targetId')}"
        note_devtools(inner, str(carried.get("method")), carried.get("params") or {}, None)
    elif method in worlds.DEVTOOLS_SCRIPTS:
        held = params.get(worlds.DEVTOOLS_SCRIPTS[method])
        if held is not None or method not in worlds.DEVTOOLS_OPTIONAL:
            record(f"CDPSession.send {method}", held, *world_named(session, method, params))
    elif method in DEVTOOLS_ADDRESSES:
        if _holds_a_document(address := params.get(DEVTOOLS_ADDRESSES[method])):
            record(f"CDPSession.send {method}", address, PAGES_WORLD, _AN_ADDRESS)
    elif method not in OTHER_DEVTOOLS_METHODS:
        caller = _who_asked()
        if caller is not None and caller.in_app:
            _unread.append(
                f"{caller} sent a DevTools method tests/_page_script_recorder.py has no reading of: {method}. Add "
                "it to OTHER_DEVTOOLS_METHODS there, or with the parameter that holds its script to "
                "DEVTOOLS_SCRIPTS in tests/_page_script_worlds.py"
            )


def note_event(session: str, method: str, params: dict[str, Any]) -> None:
    """Read one DevTools event `session` was told: a context Chromium reports destroyed, or every context of the
    session it reports cleared, is no longer the controller's world there."""
    if method == "Runtime.executionContextDestroyed":
        _CONTROLLERS_WORLDS.discard((session, params.get("executionContextId")))
    elif method == "Runtime.executionContextsCleared":
        _CONTROLLERS_WORLDS.difference_update({vouched for vouched in _CONTROLLERS_WORLDS if vouched[0] == session})


def world_named(session: str, method: str, params: dict[str, Any]) -> tuple[str, str]:
    """The world a DevTools call on `session` runs its script in, and what told it: the controller's only where the
    method's own parameter names a context Chromium answered Page.createIsolatedWorld with, for the controller's
    world name, on that session. Everything else counts as the page's world: a call that names no context, or
    names it by an object, a unique id or another method's parameter, or one nothing vouches for."""
    name = _CONTEXT_PARAMETER.get(method)
    context = None if name is None else params.get(name)
    if context is None:
        return PAGES_WORLD, "it names no execution context by the parameter its method reads one from"
    answer = f"Chromium answered Page.createIsolatedWorld({WORLD_NAME!r}) with on this session"
    if (session, context) in _CONTROLLERS_WORLDS:
        return CONTROLLERS_WORLD, f"it names execution context {context}, which {answer}"
    return PAGES_WORLD, f"it names execution context {context}, which is none {answer}"


def _who_asked() -> Caller | None:
    caller = _CALLER.get()
    # Not through the async API: whatever the stack shows.
    return calling_code(sys._getframe(1)) if caller is _NOBODY_ASKED else caller


def record(message: str, script: Any, world: str, told_by: str) -> None:
    """Keep one run, with whoever asked for it."""
    runs.append(Run(_who_asked(), message, script if isinstance(script, str) else repr(script), world, told_by))


def judged(run: Run) -> str | None:
    """Why a run is not one SITES holds, or None: a run with no caller on record; and one a module under app/ asked
    for, outside the controller's world, by a kind of message or with a text that SITES does not hold for the
    function that asked. A run is judged after its test's phase, not as it is sent: the first judgement reads every
    module under app/."""
    if run.caller is None:
        return f"a script was sent with no calling code on record ({run.message}): {_shown(run.script)}"
    if not run.caller.in_app or run.world == CONTROLLERS_WORLD:
        return None
    pins = (worlds.digest(run.script), worlds.ANY_SCRIPT, worlds.PLAYWRIGHTS_OWN)
    if not worlds.allowed(run.caller.path, run.caller.function).isdisjoint((run.kind, pin) for pin in pins):
        return None
    return (
        f"{run.caller} ran a script outside the controller's world that tests/_page_script_worlds.py does not hold "
        f"for that function ({run.message}; {run.told_by}): {_shown(run.script)}"
    )


def _shown(script: str) -> str:
    text = " ".join(script.split())
    return text if len(text) <= 160 else f"{text[:160]}… ({len(script)} characters)"


def unlisted() -> list[str]:
    """Why each run since the last take is not one SITES holds, once each: empty where they all are."""
    return list(dict.fromkeys([*_unread, *(problem for run in runs if (problem := judged(run)))]))


def take_unlisted() -> list[str]:
    """`unlisted`, and the runs start again empty."""
    taken = unlisted()
    runs.clear()
    _unread.clear()
    return taken


UNLISTED = f"the controller's code ran a script outside its own world that SITES does not hold. {worlds.ADVICE}:"
