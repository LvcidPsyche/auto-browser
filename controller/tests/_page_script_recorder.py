"""Wraps Playwright's client to record, as Runs, the messages the tables below name, with the calling code and world.

`install` wraps the coroutine methods of the async API, which note their caller, and the connection's
`send_message_to_server` and `dispatch`. `judged` compares a run with SITES (tests/_page_script_worlds.py), and
tests/_real_browser_shards.py fails a test by `take_unlisted`. A wrapped call binds its arguments as it is awaited,
not as it is made.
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

# Playwright messages recorded as runs, with the parameter recorded as the script (None: the message's params).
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
# Messages recorded as runs where one of these options is set to a value outside _OPTION_OFF.
SCRIPT_OPTIONS = {
    "tracingStart": ("snapshotDom",),
    "newContext": ("serviceWorkers", "selectorEngines"),
    "launchPersistentContext": ("serviceWorkers", "selectorEngines"),
}
_OPTION_OFF = (None, False, "allow", [])
# Messages and DevTools methods whose address parameter is recorded as a run where it matches
# worlds.HTML_IN_AN_ADDRESS.
ADDRESS_MESSAGES = {"goto": ("url",)}
DEVTOOLS_ADDRESSES = {"Page.navigate": "url", "Target.createTarget": "url"}
_HTML_ADDRESS = re.compile(rf"[\x00-\x20]*(?:{worlds.HTML_IN_AN_ADDRESS})", re.IGNORECASE)
_AN_ADDRESS = "an address that holds a document or a script of its own runs it in the page's world"
# The other DevTools methods app/ names, besides worlds.DEVTOOLS_SCRIPTS.
OTHER_DEVTOOLS_METHODS = frozenset(
    {
        "Accessibility.getFullAXTree",
        "Animation.getPlaybackRate",
        "Browser.getVersion",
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
# The parameter `world_named` reads a method's execution context from.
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
        """The message after its sender's type: after the space for a DevTools method, else after the dot."""
        return self.message.rpartition(" " if " " in self.message else ".")[2]


_NOBODY_ASKED = object()
_CALLER: ContextVar[Any] = ContextVar("page_script_caller", default=_NOBODY_ASKED)
# (CDP session, execution context) pairs from Chromium's answers to Page.createIsolatedWorld(WORLD_NAME).
_CONTROLLERS_WORLDS: set[tuple[str, Any]] = set()

# Runs since the last take, and the recorder's own errors.
runs: list[Run] = []
_unread: list[str] = []
# Set by `install` where wrapping fails.
not_installed: str | None = None


@functools.cache
def _place(filename: str) -> tuple[bool, str] | None:
    """(under app/, relative path) for a file under app/ or tests/ other than this one; else None."""
    if filename == _OWN_FILE or filename.startswith("<"):
        return None
    path = Path(filename).resolve()
    for in_app, root in ((True, worlds.APP), (False, _TESTS)):
        if path.is_relative_to(root):
            return in_app, path.relative_to(root).as_posix()
    return None


def function_of(code: Any) -> str:
    """A code object's qualified name without its `<...>` parts, as tests/_page_script_worlds.py names functions."""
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
    """Wraps the coroutine function `method` so that its coroutine sets `_CALLER` to the calling code as it starts:
    a context variable, as the coroutine may be awaited in another task."""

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

        # Named as the method's own coroutine would be.
        run.__name__, run.__qualname__ = method.__name__, method.__qualname__
        return run()

    # Marked as a coroutine function, for unittest.mock's autospec.
    if hasattr(inspect, "markcoroutinefunction"):
        inspect.markcoroutinefunction(called)
    else:  # Python 3.11: asyncio's marker, which unittest.mock reads there
        called._is_coroutine = asyncio.coroutines._is_coroutine  # type: ignore[attr-defined]
    return called


def install() -> None:
    """Wraps the async API's coroutine methods and the connection, once. On failure, puts back what it wrapped and
    sets `not_installed`."""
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
    """Wraps the connection's send_message_to_server to pass a message to `_note` once it is sent."""

    @functools.wraps(send)
    def send_message_to_server(self: Any, object: Any, method: str, params: Any, options: Any) -> Any:  # noqa: A002
        reply = send(self, object, method, params, options)
        try:
            _note(object, method, params, reply)
        except Exception as exc:  # kept in _unread; the reply is returned as sent
            sent = f"{getattr(object, '_type', type(object).__name__)}.{method}"
            _unread.append(f"the recorder could not read a {sent} message: {exc!r}")
        return reply

    send_message_to_server.__records_scripts__ = True  # type: ignore[attr-defined]
    return send_message_to_server


def hearing_what_it_is_told(dispatch: Any) -> Any:
    """Wraps the connection's dispatch to pass a CDP session's events to `note_event`."""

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
    """Whether a string address matches `_HTML_ADDRESS` with its tabs and newlines removed."""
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
                except Exception as exc:  # kept in _unread, as above
                    _unread.append(f"the recorder could not read the answer to Page.createIsolatedWorld: {exc!r}")

            reply.add_done_callback(answered)
    elif method == "Target.sendMessageToTarget":
        # Read as the message it carries, with no reply future.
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
    """Read one DevTools event on `session`: drops the contexts it reports destroyed or cleared from
    `_CONTROLLERS_WORLDS`."""
    if method == "Runtime.executionContextDestroyed":
        _CONTROLLERS_WORLDS.discard((session, params.get("executionContextId")))
    elif method == "Runtime.executionContextsCleared":
        _CONTROLLERS_WORLDS.difference_update({vouched for vouched in _CONTROLLERS_WORLDS if vouched[0] == session})


def world_named(session: str, method: str, params: dict[str, Any]) -> tuple[str, str]:
    """The world of a DevTools call on `session`, and why: the controller's where the context its method's
    `_CONTEXT_PARAMETER` names is in `_CONTROLLERS_WORLDS` for this session, else the page's."""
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
    # Without a noted caller, the stack's.
    return calling_code(sys._getframe(1)) if caller is _NOBODY_ASKED else caller


def record(message: str, script: Any, world: str, told_by: str) -> None:
    """Append a Run, with its caller."""
    runs.append(Run(_who_asked(), message, script if isinstance(script, str) else repr(script), world, told_by))


def judged(run: Run) -> str | None:
    """Why `run` is unlisted, or None. A run with no caller is unlisted; one from app/ outside the controller's world
    is compared with `worlds.allowed` for its function."""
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
    """The recorder's errors and the `judged` reasons since the last take, without repeats."""
    return list(dict.fromkeys([*_unread, *(problem for run in runs if (problem := judged(run)))]))


def take_unlisted() -> list[str]:
    """`unlisted`, then clears the runs and errors."""
    taken = unlisted()
    runs.clear()
    _unread.clear()
    return taken


UNLISTED = f"the controller's code ran a script outside its own world that SITES does not hold. {worlds.ADVICE}:"
