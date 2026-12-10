"""DevTools sessions of a test's own that read Chromium's `Debugger.scriptParsed` events and `DOM.getDocument`."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import re
from collections.abc import AsyncIterator, Awaitable, Iterable, Iterator
from functools import cache
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import playwright
from playwright.async_api import Error as PlaywrightError

# Attributes whose value `_runnable_attributes` matches against `_RUNNABLE_ADDRESS`.
_ADDRESSED = frozenset({"href", "src", "action", "formaction", "data", "xlink:href"})
_RUNNABLE_ADDRESS = re.compile(r"(?:javascript|data):", re.IGNORECASE)
_URL_SPACE = "".join(map(chr, range(0x21)))  # what a URL parser strips before the scheme


def _runnable_address(value: str) -> bool:
    return bool(_RUNNABLE_ADDRESS.match(re.sub(r"[\t\n\r]", "", value).lstrip(_URL_SPACE)))


def _runnable_attributes(attributes: Iterable[tuple[str, str]]) -> Iterator[tuple[str, str]]:
    for name, value in attributes:
        name = name.lower()
        if name.startswith("on") or name == "srcdoc" or (name in _ADDRESSED and _runnable_address(value)):
            yield name, value


class _Served(HTMLParser):
    """The HTML parser `served` runs over each markup text."""

    def __init__(self) -> None:
        super().__init__()
        self.runnable: set[tuple[str, str]] = set()
        self._script: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.runnable |= set(_runnable_attributes((name, value or "") for name, value in attrs))
        self._script = [] if tag == "script" else None

    def handle_data(self, data: str) -> None:
        if self._script is not None:
            self._script.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._script is not None:
            self.runnable.add(("script", "".join(self._script)))
        self._script = None


def served(*markup: str) -> set[tuple[str, str]]:
    runnable: set[tuple[str, str]] = set()
    for text in markup:
        parser = _Served()
        parser.feed(text)
        parser.close()
        runnable |= parser.runnable
    return runnable


def _runnable(node: dict[str, Any], url: str = "") -> Iterator[tuple[str, str, str]]:
    """Walks a DOM.getDocument node, yielding (document address, name, value) for `_runnable_attributes` and script
    texts."""
    url = node.get("documentURL") or url
    attributes = node.get("attributes", [])
    for name, value in _runnable_attributes(zip(attributes[::2], attributes[1::2])):
        yield url, name, value
    if node.get("localName") == "script":
        yield url, "script", "".join(child.get("nodeValue", "") for child in node.get("children", []))
    for key in ("children", "shadowRoots", "contentDocument", "templateContent"):
        nested = node.get(key) or []
        for child in [nested] if isinstance(nested, dict) else nested:
            yield from _runnable(child, url)


# The label of a script compiled in a default context.
DEFAULT_CONTEXT = "the frame's default context"
MARK = re.compile(r"world-check: ([\w. ]+)")
# Target types whose markup `read` reads.
_DOCUMENTS = ("page", "iframe")
_ANSWER_SECONDS = 10
# How Chromium answers a call to a target, a session or a script that has gone.
_GONE = re.compile(r"No (?:session|target) with given id|No script for id|[Tt]arget closed|[Ss]ession closed")


class _Unanswered(Exception):
    """A DevTools call answered with an error."""


class Renderer:
    """DevTools sessions of the test's own on page targets and the targets they auto-attach. `listen` starts target
    discovery; `read` collects the compiled scripts and the markup."""

    def __init__(self, browser: Any) -> None:
        self.browser = browser
        self._ids = itertools.count(1)
        # Call id: (answer future, whether it is a wrapping message's id, session).
        self._answers: dict[int, tuple[asyncio.Future[dict[str, Any]], bool, str]] = {}
        self._parent: dict[str, str | None] = {}
        self._type: dict[str, str] = {}
        self._gone: set[str] = set()
        self._attached: set[str] = set()
        self._contexts: dict[tuple[str, int], dict[str, Any]] = {}
        self._tasks: list[asyncio.Future[Any]] = []
        self._scripts: list[tuple[str, str, asyncio.Future[str | None]]] = []
        self._taken = 0
        self._sources: dict[str, str] = {}
        self._in_default: list[str] = []
        self._addresses: list[str] = []
        self.closed = False
        # What `read` collects: marked scripts by context; markup as (address, name, value) with the step that first
        # read it; target addresses matching `_RUNNABLE_ADDRESS`, with that step.
        self.compiled: dict[str, set[str]] = {}
        self.markup: dict[tuple[str, str, str], str] = {}
        self.addresses: dict[str, str] = {}

    async def listen(self) -> None:
        self.browser.on("Target.targetCreated", self._target)
        self.browser.on("Target.targetInfoChanged", self._target)
        self.browser.on("Target.detachedFromTarget", lambda event: self._detached(event["sessionId"]))
        self.browser.on(
            "Target.receivedMessageFromTarget", lambda event: self._received(event["sessionId"], event["message"])
        )
        await self.browser.send("Target.setDiscoverTargets", {"discover": True})

    def _target(self, event: dict[str, Any]) -> None:
        info = event["targetInfo"]
        if self.closed:
            return
        if _runnable_address(info["url"]):
            self._addresses.append(info["url"])
        if info["type"] == "page" and info["targetId"] not in self._attached:
            self._attached.add(info["targetId"])
            self._start(self._attach(info["targetId"]))

    def _start(self, work: Awaitable[Any]) -> asyncio.Future[Any]:
        task = asyncio.ensure_future(work)
        self._tasks.append(task)
        return task

    async def _attach(self, target: str) -> None:
        try:
            attached = await self.browser.send("Target.attachToTarget", {"targetId": target, "flatten": False})
        except PlaywrightError as error:
            if _GONE.search(error.message):
                return
            raise
        self._parent[attached["sessionId"]], self._type[attached["sessionId"]] = None, "page"
        await self._set_up(attached["sessionId"], waiting=False)

    async def _set_up(self, session: str, *, waiting: bool) -> None:
        """Enables Runtime and Debugger on `session`, auto-attach for documents, and resumes a waiting target. The calls
        are sent before their answers are awaited, as a waiting target answers once resumed."""
        calls: list[tuple[str, dict[str, Any]]] = [
            ("Runtime.enable", {}),
            ("Debugger.enable", {}),
            ("Debugger.setSkipAllPauses", {"skip": True}),
        ]
        if self._type[session] in _DOCUMENTS:
            calls.append(
                ("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": True, "flatten": False})
            )
        if waiting:
            calls.append(("Runtime.runIfWaitingForDebugger", {}))
        try:
            answers = [await self._post(session, method, params) for method, params in calls]
            for (method, _), answer in zip(calls, answers):
                await self._answer(answer, method)
        except _Unanswered as error:
            if not self._went(session, error):
                raise

    async def _post(self, session: str, method: str, params: dict[str, Any]) -> asyncio.Future[dict[str, Any]]:
        """Send a call on `session`, wrapped in Target.sendMessageToTarget per parent session, and return its answer's
        future."""
        number = next(self._ids)
        answer: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._answers[number] = (answer, False, session)
        message = json.dumps({"id": number, "method": method, "params": params})
        on = session
        while (parent := self._parent[on]) is not None:
            wrapper = next(self._ids)
            self._answers[wrapper] = (answer, True, session)
            message = json.dumps(
                {"id": wrapper, "method": "Target.sendMessageToTarget", "params": {"sessionId": on, "message": message}}
            )
            on = parent
        try:
            await self.browser.send("Target.sendMessageToTarget", {"sessionId": on, "message": message})
        except PlaywrightError as error:
            raise _Unanswered(f"{method}: {error.message}") from None
        return answer

    async def _answer(self, answer: asyncio.Future[dict[str, Any]], method: str) -> dict[str, Any]:
        try:
            reply = await asyncio.wait_for(answer, _ANSWER_SECONDS)
        finally:
            for number in [number for number, (waiting, _, _) in self._answers.items() if waiting is answer]:
                del self._answers[number]
        if "error" in reply:
            raise _Unanswered(f"{method}: {reply['error'].get('message')}")
        return reply["result"]

    async def send(self, session: str, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return await self._answer(await self._post(session, method, params or {}), method)

    def _went(self, session: str, error: Exception) -> bool:
        return session in self._gone or bool(_GONE.search(str(error)))

    def _received(self, session: str, text: str) -> None:
        message = json.loads(text)
        if "id" in message:
            answer, wrapper, _ = self._answers.get(message["id"], (None, False, ""))
            if answer is not None and not answer.done() and (not wrapper or "error" in message):
                answer.set_result(message)
            return
        method, params = message["method"], message.get("params") or {}
        if self.closed:
            return
        if method == "Target.receivedMessageFromTarget":
            self._received(params["sessionId"], params["message"])
        elif method == "Target.attachedToTarget":
            child = params["sessionId"]
            self._parent[child], self._type[child] = session, params["targetInfo"]["type"]
            if _runnable_address(params["targetInfo"]["url"]):
                self._addresses.append(params["targetInfo"]["url"])
            self._start(self._set_up(child, waiting=True))
        elif method == "Target.detachedFromTarget":
            self._detached(params["sessionId"])
        elif method == "Runtime.executionContextCreated":
            self._contexts[(session, params["context"]["id"])] = params["context"]
        elif method == "Debugger.scriptParsed":
            # Placed by the event's aux data, or by its context's announcement; without either, as a default context.
            context = self._contexts.get((session, params["executionContextId"]), {})
            aux = params.get("executionContextAuxData") or context.get("auxData")
            where = (
                DEFAULT_CONTEXT
                if not aux or aux.get("isDefault")
                else f"an isolated context named {context.get('name')!r}"
            )
            self._scripts.append((where, params["hash"], self._start(self._source(session, params["scriptId"]))))

    def _detached(self, session: str) -> None:
        gone = {session} | {child for child in self._parent if self._under(child, session)}
        self._gone |= gone
        for answer, _, on in list(self._answers.values()):
            if on in gone and not answer.done():
                answer.set_result({"error": {"message": "Session closed"}})

    def _under(self, child: str, session: str) -> bool:
        while (child := self._parent.get(child)) is not None:  # type: ignore[assignment]
            if child == session:
                return True
        return False

    async def _source(self, session: str, script: str) -> str | None:
        """A script's source by Debugger.getScriptSource; None where its session or the script is gone."""
        try:
            return (await self.send(session, "Debugger.getScriptSource", {"scriptId": script}))["scriptSource"]
        except _Unanswered as error:
            if self._went(session, error):
                return None
            raise

    async def _document(self, session: str) -> list[tuple[str, str, str]]:
        try:
            root = (await self.send(session, "DOM.getDocument", {"depth": -1, "pierce": True}))["root"]
        except _Unanswered as error:
            if self._went(session, error):
                return []
            raise
        return list(_runnable(root))

    async def read(self, step: str) -> None:
        """Lists the targets and reads the documents' markup, repeating while a round starts tasks. Records new markup
        and addresses under `step`, and the scripts announced since the last read."""
        while True:
            started = len(self._tasks)
            for info in (await self.browser.send("Target.getTargets"))["targetInfos"]:
                self._target({"targetInfo": info})
            documents = [session for session, kind in self._type.items() if kind in _DOCUMENTS]
            held = await asyncio.gather(
                *(self._document(session) for session in documents if session not in self._gone)
            )
            for found in itertools.chain.from_iterable(held):
                self.markup.setdefault(found, step)
            await asyncio.gather(*self._tasks)
            if len(self._tasks) == started:
                break
        for url in self._addresses:
            self.addresses.setdefault(url, step)
        for where, hashed, source in self._scripts[self._taken :]:
            if where == DEFAULT_CONTEXT:
                self._in_default.append(hashed)
            if source.result() is not None:
                self._sources[hashed] = source.result()
                for name in MARK.findall(source.result()):
                    self.compiled.setdefault(name, set()).add(where)
        self._taken = len(self._scripts)

    def in_default(self) -> tuple[list[str], list[str]]:
        """The sources of the scripts compiled in a default context, and Chromium's hashes (SHA-256 of the UTF-8 text)
        of those with no source read."""
        return (
            [self._sources[hashed] for hashed in self._in_default if hashed in self._sources],
            [hashed for hashed in self._in_default if hashed not in self._sources],
        )

    def context(self, *, default: bool, name: str = "") -> dict[str, Any]:
        """The latest context announced in a frame: its default one, or the isolated one called `name`."""
        return [
            context
            for context in self._contexts.values()
            if context.get("auxData", {}).get("isDefault") is default and context["name"] == name
        ][-1]


@contextlib.asynccontextmanager
async def listening(browser: Any) -> AsyncIterator[Renderer]:
    """A listening renderer on a new browser CDP session, marked closed and detached on exit."""
    session = await browser.new_browser_cdp_session()
    renderer = Renderer(session)
    try:
        await renderer.listen()
        yield renderer
    finally:
        renderer.closed = True
        await session.detach()


# A JavaScript string in single quotes, and its escapes.
_JS_STRING = re.compile(r"'((?:[^'\\\n]|\\.)*)'", re.DOTALL)
_JS_ESCAPE = re.compile(r"\\(u\{[0-9a-fA-F]+\}|u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|\r\n|.)", re.DOTALL)
_JS_ESCAPED = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    "0": "\0",
    "\n": "",
    "\r\n": "",
    "\r": "",
}
# The driver's wrapper around a bundle: `(() => { const module = {}; <module> return new
# (module.exports.<Script>())(globalThis, <options>); })();`.
_BUNDLE_START = ["(()", "=>", "{", "const", "module", "=", "{};"]
_BUNDLE_END = re.compile(r"\s*return new \(module\.exports\.(\w+)\(\)\)\(globalThis, (.*)\);\s*\}\)\(\);\s*", re.DOTALL)


def _js_unescaped(match: re.Match[str]) -> str:
    code = match.group(1)
    if len(code) > 1 and code[0] in "ux":
        return chr(int(code[1:].strip("{}"), 16))
    return _JS_ESCAPED.get(code, code)


@cache
def _playwrights_modules() -> dict[str, str]:
    """The module texts of Playwright's injected and utility scripts, unescaped from the installed driver's
    coreBundle.js."""
    bundle = (Path(playwright.__file__).parent / "driver/package/lib/coreBundle.js").read_text(encoding="utf-8")
    modules = {}
    for script, generated in (("InjectedScript", "injectedScriptSource"), ("UtilityScript", "utilityScriptSource")):
        start = bundle.index(f"// packages/playwright-core/src/generated/{generated}.ts")
        literal = _JS_STRING.match(bundle, bundle.index(" = '", start) + 3)
        assert literal is not None, generated
        text = _JS_ESCAPE.sub(_js_unescaped, literal.group(1))
        modules[script] = text.encode("utf-16", "surrogatepass").decode("utf-16")
    return modules


def playwrights_bundle(source: str) -> bool:
    """Whether `source` is a `_playwrights_modules` text in the driver's wrapper, by `_BUNDLE_START`, `_BUNDLE_END`
    and the options the function checks."""
    for script, module in _playwrights_modules().items():
        before, found, after = source.partition(module)
        end = _BUNDLE_END.fullmatch(after)
        if found and end and before.split() == _BUNDLE_START and end.group(1) == script:
            options = json.loads(end.group(2))
            return isinstance(options, bool) if script == "UtilityScript" else options.get("customEngines") == []
    return False
