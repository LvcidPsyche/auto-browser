"""Where the controller's own code runs script in a browser, and the world each place runs it in.

The controller has an isolated world of its own for its scripts (app/browser/element_world.py); what Playwright
evaluates for it (a locator's or a handle's `evaluate`, an init script) runs in the page's main world. SITES lists
the places under app/ that do either, by module, function and the use as it is written, each with its class and what
it does.

`found()` reads the modules for the uses the constants below describe, and `audit()` compares them with SITES:
tests/test_page_script_worlds.py fails for a use SITES lacks, and for an entry whose use is gone.
tests/_page_script_recorder.py records what a real browser was sent, and judges each run by `allowed()`.
"""

from __future__ import annotations

import ast
import hashlib
import importlib
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

import app
from tests._module_strings import PY, module_strings

# The package that is imported, so that what is read is what runs.
APP = Path(app.__file__).resolve().parent

# The classes of SITES. An entry is in the class of the world its script runs in, or of the page it is sent to.
CONTROLLERS_WORLD = "the controller's world"
PAGES_WORLD_ELEMENT = "the page's world: what Playwright evaluates on an element"
PAGES_WORLD_PAGE = "the page's world: the page's own state and scripts"
OWN_PAGE = "a page of the controller's own, which no session browses"
NO_BROWSER = "no browser: a method of the same name, or markup the controller serves"
SESSION_PAGES = "a session's contexts and pages"
# The classes by whose entries a function may send a script outside the controller's world (`allowed`).
SENDING = (PAGES_WORLD_ELEMENT, PAGES_WORLD_PAGE, OWN_PAGE)

# An entry's `pin` is what its use may send: the `digest` of one fixed text, or one of these two. An entry without a
# pin sends nothing of its own. A script put together as the program runs: every reference to its function is then a
# use, and that function's source is pinned in SOURCES.
ANY_SCRIPT = "any script"
PLAYWRIGHTS_OWN = "a script of Playwright's own"

# Playwright's calls that run a script in a page's main world, or put markup there that can hold one, each with the
# messages that carry it to the driver. From all_inner_texts on, the script is one of Playwright's own, or the
# markup is served to the page: Chromium compiles it in the frame's default context (Debugger.scriptParsed, under
# Playwright 1.65.2), where a plain click or a text read compiles only in Playwright's own isolated world.
SCRIPT_CALLS = {
    "evaluate": ("evaluateExpression",),
    "evaluate_handle": ("evaluateExpressionHandle",),
    "evaluate_all": ("evalOnSelectorAll",),
    "eval_on_selector": ("evalOnSelector",),
    "eval_on_selector_all": ("evalOnSelectorAll",),
    "wait_for_function": ("waitForFunction",),
    "add_init_script": ("addInitScript",),
    "expose_binding": ("exposeBinding",),
    "expose_function": ("exposeBinding",),
    "add_script_tag": ("addScriptTag",),
    "set_content": ("setContent",),
    "all_inner_texts": ("evalOnSelectorAll",),
    "all_text_contents": ("evalOnSelectorAll",),
    "dispatch_event": ("dispatchEvent",),
    "add_style_tag": ("addStyleTag",),
    "fulfill": ("fulfill",),
    "route_from_har": ("harOpen", "fulfill"),
    "route_web_socket": ("setWebSocketInterceptionPatterns",),
}
# Where the script is among a call's arguments when it is not the first, and the keywords that name it.
_SCRIPT_POSITION = {"eval_on_selector": 1, "eval_on_selector_all": 1}
_SCRIPT_KEYWORDS = ("expression", "script", "content", "html", "body", "path", "url")
# Calls that make a context of pages.
CONTEXT_CALLS = frozenset({"new_context", "launch_persistent_context"})
# Read where it is an attribute: Playwright's registry of selector engines (an engine's script runs in a page), a
# context's trace (Playwright takes its snapshots with a script of its own in each document) and clock (installed
# by one), `new_page`, which on a browser makes a context of its own, and the two calls that, made on an element's
# handle, ask Playwright for the handle's frame, which it finds with an expression of its own.
ATTRIBUTES = {
    "owner_frame": ("ownerFrame",),
    "set_input_files": ("ownerFrame",),
    "selectors": ("registerSelectorEngine",),
    "tracing": ("tracingStart",),
    "clock": (
        "clockInstall",
        "clockFastForward",
        "clockPauseAt",
        "clockResume",
        "clockRunFor",
        "clockSetFixedTime",
        "clockSetSystemTime",
    ),
    "new_page": (),
}
# Read where it is a keyword: a context option that, set to "block", Playwright applies with a script of its own.
OPTIONS = {"service_workers": ("newContext", "launchPersistentContext")}
# Every name read, with the messages its use can send a script by.
LISTED: dict[str, tuple[str, ...]] = {**SCRIPT_CALLS, **dict.fromkeys(CONTEXT_CALLS, ()), **ATTRIBUTES, **OPTIONS}

# The DevTools methods that run a script, add one to a document, bind a function into a page, or write markup or a
# handler there, each with the parameter that holds it. Without that parameter, one of DEVTOOLS_OPTIONAL sends none.
DEVTOOLS_SCRIPTS = {
    "Runtime.evaluate": "expression",
    "Runtime.callFunctionOn": "functionDeclaration",
    "Runtime.compileScript": "expression",
    "Runtime.runScript": "scriptId",
    "Runtime.addBinding": "name",
    "Page.addScriptToEvaluateOnNewDocument": "source",
    "Page.addScriptToEvaluateOnLoad": "scriptSource",
    "Page.reload": "scriptToEvaluateOnLoad",
    "Page.setDocumentContent": "html",
    "Target.exposeDevToolsProtocol": "bindingName",
    "DOM.setOuterHTML": "outerHTML",
    "DOM.setAttributeValue": "value",
    "DOM.setAttributesAsText": "text",
    "Debugger.evaluateOnCallFrame": "expression",
    "Debugger.setBreakpoint": "condition",
    "Debugger.setBreakpointByUrl": "condition",
    "Debugger.setBreakpointOnFunctionCall": "condition",
    "Debugger.setScriptSource": "scriptSource",
    "Fetch.fulfillRequest": "body",
}
DEVTOOLS_OPTIONAL = frozenset(
    {"Page.reload", "Debugger.setBreakpoint", "Debugger.setBreakpointByUrl", "Debugger.setBreakpointOnFunctionCall"}
)
# An address that holds a script, or a document of its own that can hold one.
HTML_IN_AN_ADDRESS = r"javascript:|data:\s*(?:text/html|application/xhtml\+xml|image/svg\+xml)"
# In a string: those methods (Page.reload by its parameter) and the one that makes a world; the selector engines
# that run in the page's world; a script element, in markup or made by createElement or createElementNS; a handler
# attribute in markup or set by setAttribute; insertAdjacentHTML, an innerHTML or outerHTML assignment,
# document.write, setHTMLUnsafe, parseHTMLUnsafe and createContextualFragment; and such an address.
SCRIPT_TEXTS = re.compile(
    r"Runtime\.evaluate|callFunctionOn|compileScript|runScript|(?:add)?scriptToEvaluateOn\w+|evaluateOnCallFrame"
    r"|Runtime\.addBinding|exposeDevToolsProtocol|createIsolatedWorld|setDocumentContent"
    r"|setOuterHTML|setAttributeValue|setAttributesAsText|Debugger\.setBreakpoint\w*|setScriptSource|fulfillRequest"
    r"|_react\s*=|_vue\s*=|<script|createElement(?:NS)?\([^;]*?['\"`]script"
    r"|<[a-z][^>]*?[\s/]on[a-z]+\s*=|setAttribute(?:NS)?\([^)]*?['\"`]on[a-z]+['\"`]"
    r"|insertAdjacentHTML|\.(?:inner|outer)HTML\s*\+?=(?!=)|document\.write|setHTMLUnsafe|parseHTMLUnsafe"
    rf"|createContextualFragment|{HTML_IN_AN_ADDRESS}",
    re.IGNORECASE,
)
# What to do about a use or a run SITES does not hold.
ADVICE = (
    "Run it in the controller's world (ElementIds.evaluate, ElementTarget.evaluate), or add it to SITES in "
    "tests/_page_script_worlds.py with its class, its pin and what it does"
)
_DOTTED_NAME = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")
_NAMED_SCOPES = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
MODULE_LEVEL = "<module>"


def digest(text: str) -> str:
    """The pin of one fixed text."""
    return hashlib.sha256(text.encode()).hexdigest()[:12]


@dataclass(frozen=True)
class Site:
    """One entry of SITES: the use `use` in `function` of the module `path` (under app/), as `found()` reads it."""

    path: str
    function: str
    use: str
    world: str
    why: str
    script: str | None = None
    count: int = 1
    pin: str | None = None


@dataclass(frozen=True)
class Found:
    """A use as the source holds it. `script` is the argument a call passes as its script, as written: "" for a call
    that passes none, None for a use that is no call. `kinds` are the messages it can send a script by."""

    path: str
    function: str
    use: str
    script: str | None
    line: int
    kinds: tuple[str, ...] = field(default=(), compare=False)

    def __str__(self) -> str:
        return f"app/{self.path}:{self.line} in {self.function}: {self.use}{_passing(self.script)}"


def _passing(script: str | None) -> str:
    return "" if script is None else f"({script})"


@dataclass(frozen=True)
class _Carrier:
    """A function whose every use is read. One that hands its parameter `parameter` (argument `position` of a call
    of it) on as a script is read for the script each call names; one defined inside another function (`within`:
    its module and that function) is called only there. One with no parameter is read by its name alone."""

    name: str
    parameter: str | None = None
    position: int = 0
    within: tuple[str, str] | None = None


class _Module:
    """One module's uses. Each node is read with the named scopes it is in (classes and functions, not lambdas)."""

    def __init__(self, path: str, tree: ast.Module) -> None:
        self.path = path
        self.tree = tree
        self._parents: dict[int, ast.AST] = {}
        self._scopes: dict[int, tuple[ast.AST, ...]] = {}
        # Every attribute, name, renamed import, class pattern and option read, by its name.
        self._named: dict[str, list[ast.AST]] = {}
        literals = {id(node): (node, text) for node, text in module_strings(tree)}
        sums: list[ast.BinOp] = []
        # One walk, kept off Python's own stack: an expression may nest deeper than a function may call itself.
        stack: list[tuple[ast.AST, tuple[ast.AST, ...]]] = [(tree, ())]
        while stack:
            node, scopes = stack.pop()
            around = _evaluated_around(node)
            for child in ast.iter_child_nodes(node):
                # A function's decorators, defaults and annotations, and a class's bases, run in the scope around it.
                within = scopes[:-1] if id(child) in around else scopes
                self._parents[id(child)] = node
                self._scopes[id(child)] = within
                for name in _names_of(child):
                    self._named.setdefault(name, []).append(child)
                if isinstance(child, ast.Constant) and isinstance(child.value, bytes):
                    literals[id(child)] = (child, child.value.decode("latin-1"))
                if _is_sum(child) and not _is_sum(node):
                    sums.append(child)
                stack.append((child, (*within, child) if isinstance(child, (*_NAMED_SCOPES, ast.Lambda)) else within))
        # A chain of `+` is read as the one text it makes, with PY for an operand that is no literal.
        for chain in sums:
            operands = _operands(chain)
            if any(id(operand) in literals for operand in operands):
                literals[id(chain)] = (chain, "".join(literals.pop(id(operand), (None, PY))[1] for operand in operands))
        # Every string and bytes literal, docstrings aside (tests/_module_strings.py).
        self.strings = list(literals.values())

    def function_of(self, node: ast.AST) -> str:
        names = [scope.name for scope in self._scopes.get(id(node), ()) if isinstance(scope, _NAMED_SCOPES)]
        return ".".join(names) or MODULE_LEVEL

    def _call_of(self, node: ast.AST) -> ast.Call | None:
        parent = self._parents.get(id(node))
        return parent if isinstance(parent, ast.Call) and parent.func is node else None

    def _found(self, node: ast.AST, use: str, script: str | None, kinds: tuple[str, ...] = ()) -> Found:
        return Found(self.path, self.function_of(node), use, script, node.lineno, kinds)

    def uses(self) -> Iterator[tuple[Found, ast.AST]]:
        """Every use of a listed name or text, with its node."""
        for name, kinds in LISTED.items():
            for node in self._named.get(name, ()):
                if name in ATTRIBUTES and not isinstance(node, ast.Attribute):
                    continue
                if name in OPTIONS and not isinstance(node, ast.keyword):
                    continue
                call = self._call_of(node) if name in SCRIPT_CALLS else None
                script = None if call is None else _argument(call, _SCRIPT_POSITION.get(name, 0), _SCRIPT_KEYWORDS)
                yield self._found(node, _spelled(node, name), script, kinds), node
        for node, text in self.strings:
            held = {
                match.group(0): tuple(
                    method
                    for method, parameter in DEVTOOLS_SCRIPTS.items()
                    if method.endswith(match.group(0)) or parameter == match.group(0)
                )
                for match in SCRIPT_TEXTS.finditer(text)
            }
            if text not in held and _DOTTED_NAME.fullmatch(text) and LISTED.keys() & set(text.split(".")):
                held[text] = tuple(kind for part in text.split(".") for kind in LISTED.get(part, ()))
            for spelled in sorted(held):
                yield self._found(node, f'"{spelled}"', None, held[spelled]), node

    def carrier_of(self, found: Found, node: ast.AST) -> _Carrier | None:
        """The function whose parameter a use hands on as its script: the nearest function around it that takes a
        parameter of that name. The name is the script a call passes, where that is a bare name; for a DevTools
        method named in a string, the name of the method's own script parameter (`expression`), which the function
        around it then takes and sends. None where no function takes it (a lambda's is none: nothing calls a lambda
        by name)."""
        if found.script is None:
            names = [DEVTOOLS_SCRIPTS[kind] for kind in found.kinds if kind in DEVTOOLS_SCRIPTS]
        else:
            names = [found.script] if found.script.isidentifier() else []
        scopes = self._scopes.get(id(node), ())
        for depth in range(len(scopes) - 1, -1, -1):
            scope = scopes[depth]
            if isinstance(scope, ast.ClassDef):
                continue
            parameters = _parameters(scope)
            names = [*names, *(bound for name in names if (bound := self._bound_from(scope, name)))]
            name = next((name for name in names if name in parameters), None)
            if name is None:
                continue
            if isinstance(scope, ast.Lambda):
                return None
            around = [outer for outer in scopes[:depth] if isinstance(outer, _NAMED_SCOPES)]
            method = bool(around) and isinstance(around[-1], ast.ClassDef) and not _is_static(scope)
            nested = bool(around) and isinstance(around[-1], _FUNCTIONS)
            return _Carrier(
                scope.name,
                name,
                parameters.index(name) - (1 if method else 0),
                (self.path, self.function_of(scope)) if nested else None,
            )
        return None

    def _bound_from(self, scope: ast.AST, name: str) -> str | None:
        """The bare name that `name` is bound to by its one plain assignment in `scope` itself, where it has one."""
        bound = [
            assigned.value
            for assigned in ast.walk(scope)
            if isinstance(assigned, ast.Assign)
            and [ast.unparse(target) for target in assigned.targets] == [name]
            and self._scopes.get(id(assigned), ())[-1:] == (scope,)
        ]
        return bound[0].id if len(bound) == 1 and isinstance(bound[0], ast.Name) else None

    def calls_of(self, carrier: _Carrier) -> Iterator[tuple[Found, ast.AST]]:
        """Every use of a carrier's name: a call with the script it passes, anything else (an alias, a string that
        names it) with none. One defined inside another function is read there only."""
        if carrier.within is not None and carrier.within[0] != self.path:
            return

        def within(node: ast.AST) -> bool:
            return carrier.within is None or f"{self.function_of(node)}.".startswith(f"{carrier.within[1]}.")

        for node in self._named.get(carrier.name, ()):
            if not within(node) or (carrier.within is not None and not isinstance(node, ast.Name)):
                continue
            call = self._call_of(node)
            script = None
            if call is not None and carrier.parameter is not None:
                script = _argument(call, carrier.position, (carrier.parameter,))
            yield self._found(node, _spelled(node, carrier.name), script), node
        for node, text in self.strings:
            # A string that is a use in its own right (a DevTools method) is read as that.
            named = _DOTTED_NAME.fullmatch(text) and carrier.name in text.split(".") and not SCRIPT_TEXTS.search(text)
            if named and within(node):
                yield self._found(node, f'"{text}"', None), node


def _names_of(node: ast.AST) -> tuple[str, ...]:
    """The names a node reads: an attribute's, a bare name's where it is read (its assignment is no use of it), the
    name an import brings in under another one, the attributes a class pattern takes out, and a keyword that is one
    of OPTIONS."""
    if isinstance(node, ast.Attribute):
        return (node.attr,)
    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
        return (node.id,)
    if isinstance(node, ast.alias) and node.asname:
        name = node.name.rpartition(".")[2]
        return (name,) if node.asname != name else ()
    if isinstance(node, ast.MatchClass):
        return tuple(node.kwd_attrs)
    if isinstance(node, ast.keyword) and node.arg in OPTIONS:
        return (node.arg,)
    return ()


def _evaluated_around(node: ast.AST) -> set[int]:
    """The parts of a function, a lambda or a class that Python evaluates in the scope around it, as it is defined."""
    if isinstance(node, (*_FUNCTIONS, ast.Lambda)):
        returns = getattr(node, "returns", None)
        parts = [*getattr(node, "decorator_list", ()), node.args, *([returns] if returns else [])]
    elif isinstance(node, ast.ClassDef):
        parts = [*node.decorator_list, *node.bases, *node.keywords]
    else:
        return set()
    return {id(part) for part in parts}


def _spelled(node: ast.AST, name: str) -> str:
    if isinstance(node, ast.MatchClass):
        return f"case {ast.unparse(node.cls)}({name}=)"
    if isinstance(node, ast.keyword):
        return f"{name}="
    return ast.unparse(node)


def _is_sum(node: ast.AST | None) -> bool:
    return isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add)


def _operands(chain: ast.BinOp) -> list[ast.expr]:
    """The operands of a chain of `+`, from left to right."""
    operands: list[ast.expr] = []
    stack: list[ast.expr] = [chain]
    while stack:
        node = stack.pop()
        if _is_sum(node):
            stack += [node.right, node.left]  # type: ignore[attr-defined]
        else:
            operands.append(node)
    return operands


def _argument(call: ast.Call, position: int, keywords: tuple[str, ...]) -> str:
    """The argument of `call` at `position`, or under the first of `keywords` it passes, as written; "" for none."""
    if len(call.args) > position and not any(isinstance(arg, ast.Starred) for arg in call.args[: position + 1]):
        return ast.unparse(call.args[position])
    by_name = {keyword.arg: keyword.value for keyword in call.keywords}
    for name in keywords:
        if name in by_name:
            return ast.unparse(by_name[name])
    return ""


def _parameters(function: ast.AST) -> list[str]:
    arguments = function.args  # type: ignore[attr-defined]
    return [argument.arg for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)]


def _is_static(function: ast.AST) -> bool:
    return any(
        isinstance(decorator, ast.Name) and decorator.id == "staticmethod"
        for decorator in function.decorator_list  # type: ignore[attr-defined]
    )


def _parsed(root: Path) -> list[_Module]:
    return [
        _Module(path.relative_to(root).as_posix(), ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
        for path in sorted(root.rglob("*.py"))
    ]


def read(
    root: Path,
    not_followed: frozenset[tuple[str, str, str]] = frozenset(),
    any_script: frozenset[str] = frozenset(),
) -> tuple[list[Found], dict[Found, list[Found]]]:
    """Every use under `root`, in the order of its modules and lines; and for each use that hands a parameter on as
    its script, the uses of the function whose parameter it is (the carrier), where the script is named. A use
    spelled as one of `not_followed` (module, function, use) is read, and makes no carrier. Every use of a function
    named in `any_script` is read too."""
    return _read(_parsed(root), not_followed, any_script)


def _read(
    modules: list[_Module], not_followed: frozenset[tuple[str, str, str]], any_script: frozenset[str]
) -> tuple[list[Found], dict[Found, list[Found]]]:
    uses: list[Found] = []
    read_at: set[tuple[int, str]] = set()
    carried: dict[Found, _Carrier] = {}
    calls: dict[_Carrier, list[Found]] = {}
    fresh = [(module, found, node) for module in modules for found, node in module.uses()]
    new = {_Carrier(name) for name in any_script}
    while fresh or new:
        for module, found, node in fresh:
            if (id(node), found.use) in read_at:
                continue
            read_at.add((id(node), found.use))
            uses.append(found)
            if (found.path, found.function, found.use) in not_followed:
                continue
            carrier = module.carrier_of(found, node)
            if carrier is not None:
                carried[found] = carrier
                if carrier not in calls:
                    new.add(carrier)
        fresh = []
        for carrier in new:
            calls[carrier] = []
            for module in modules:
                for found, node in module.calls_of(carrier):
                    calls[carrier].append(found)
                    fresh.append((module, found, node))
        new = set()
    uses.sort(key=lambda found: (found.path, found.line, found.use))
    return uses, {found: calls[carrier] for found, carrier in carried.items()}


def holdings(uses: tuple[Found, ...] | list[Found], sites: list[Site]) -> tuple[dict[Site, list[Found]], list[Found]]:
    """The uses each entry holds, and the uses none holds. An entry with a script holds the calls that pass exactly
    that script; one with none holds every other use of its spelling in its function."""
    exact = {(site.path, site.function, site.use, site.script): site for site in sites if site.script is not None}
    whole = {(site.path, site.function, site.use): site for site in sites if site.script is None}
    held: dict[Site, list[Found]] = {site: [] for site in sites}
    unheld: list[Found] = []
    for use in uses:
        key = (use.path, use.function, use.use)
        site = exact.get((*key, use.script)) or whole.get(key)
        (unheld if site is None else held[site]).append(use)
    return held, unheld


def audit(uses: tuple[Found, ...] | list[Found], sites: list[Site]) -> tuple[list[str], list[str]]:
    """What `sites` lacks of `uses`, and what it holds that `uses` does not: two lists of lines, empty where the two
    agree."""
    held, unheld = holdings(uses, sites)
    stale = [
        f"app/{site.path} in {site.function}: {site.use}{_passing(site.script)}: "
        f"listed {site.count}, found {len(held[site])}"
        for site in sites
        if len(held[site]) != site.count
    ]
    return list(dict.fromkeys(str(use) for use in unheld)), stale


def _sites(world: str, *rows: tuple[str, str, str, str | None, int, str | None, str]) -> list[Site]:
    return [
        Site(path, function, use, world, why, script, count, pin)
        for path, function, use, script, count, pin, why in rows
    ]


_ACTIONS = "browser/services/actions.py"
_SERVICE = "BrowserActionService"
_PLACED = f"{_SERVICE}.click_as_playwright_places_it"
_TARGET = "browser/element_target.py"
_OBSERVATION = "browser/services/observation.py"
_GATEWAY = "tool_gateway/gateway.py"
_PREFETCH = "browser/prefetch.py"
_ISOLATED = "runs its script through the page's isolated world (PageWorld.call)"
_SAME_NAME = "a method of the same name, which reaches no browser"
_SERVED = "markup of a page the controller serves to an operator's browser"
_A_PAGE = "opens a page in that context"

# Each row: module, function, use, the script a call passes (None: every other use so spelled there), how many, the
# pin of what it sends, and what it does.
SITES: list[Site] = [
    *_sites(
        PAGES_WORLD_ELEMENT,
        ("browser/click_target.py", "_read_selected", "page.locator(selector).first.evaluate", "DESCRIBE_TARGET_SCRIPT", 1,
         "73fa663d66f6", "reads a description of the element"),
        (_ACTIONS, "_is_enabled", "locator.evaluate", "ELEMENT_ENABLED_SCRIPT", 1, "87c648a6dcf4",
         "reads whether the element is enabled"),
        (_ACTIONS, "_ended_and_disposed.end", "handle.evaluate", "script", 1, None,
         "runs the script its caller names on a handle, which is then disposed of: the next two rows name it"),
        (_ACTIONS, _PLACED, "_ended_and_disposed", "_POINTER_WATCH_STOP_SCRIPT", 1, "4557a3bea794",
         "names the script that ends a pointer watch"),
        (_ACTIONS, f"{_SERVICE}._give_back", "_ended_and_disposed", "_POINTER_WATCH_STOP_SCRIPT", 1, "4557a3bea794",
         "names the script that ends a pointer watch"),
        (_ACTIONS, "_TypedField._focus_is_in_it", "self._found.evaluate", "ELEMENT_FOCUS_PLACE_SCRIPT", 1, "6aca214be6b7",
         "reads where keyboard focus is"),
        (_ACTIONS, f"{_SERVICE}._named_fields", "found.evaluate", "NAMED_FIELDS_SCRIPT", 1, "8b277d0c7de7",
         "reads the fields at the element, and what each is named"),
        (_ACTIONS, _PLACED, "session.page.locator(':root').evaluate", "'() => [innerWidth, innerHeight]'", 1, "8de76e2160c5",
         "reads the viewport's width and height"),
        (_ACTIONS, _PLACED, "locator.evaluate", "_PRESS_PLACE_SCRIPT", 1, "05fecdbe1c0f",
         "reads a point inside the element's box"),
        (_ACTIONS, _PLACED, "target.evaluate_handle", "_POINTER_WATCH_SCRIPT", 1, "ee6ee73a3946",
         "adds a pointer listener in the element's document"),
        (_ACTIONS, f"{_SERVICE}._place_of", "locator.evaluate", "_PRESS_PLACE_SCRIPT", 2, "05fecdbe1c0f",
         "reads a point inside the element's box, and reads it again where the box changed between two reads"),
        (_ACTIONS, f"{_SERVICE}._receives_pointer_at", "locator.evaluate", "_RECEIVES_POINTER_SCRIPT", 1, "e875bbb4e3dd",
         "reads the element at a point of the viewport"),
        (_ACTIONS, f"{_SERVICE}._receives_pointer_at", "node.evaluate", "_POINTER_SEEN_SCRIPT", 1, "cd4a49ac7ac1",
         "reads that listener's record, and ends it"),
        (_ACTIONS, f"{_SERVICE}._receives_pointer_at", "node.evaluate", "_RECEIVES_POINTER_SCRIPT", 1, "e875bbb4e3dd",
         "reads the same of the element's handle"),
        (_ACTIONS, f"{_SERVICE}._has_focus", "locator.evaluate", "ELEMENT_HAS_FOCUS_SCRIPT", 1, "18ca3b31d556",
         "reads whether keyboard focus is in the element"),
        (_ACTIONS, f"{_SERVICE}._find_one_time_code_field", "candidate.evaluate", "FIELD_ATTRIBUTES_SCRIPT", 1, "4494d6bfaf00",
         "reads a field's attributes"),
        (_ACTIONS, f"{_SERVICE}._receives_pointer_at", "node.owner_frame", None, 1, PLAYWRIGHTS_OWN,
         "asks Playwright for the frame of the element's handle, which it finds with an expression of its own"),
        (_TARGET, "ElementTarget.set_input_files", "handle.set_input_files", None, 1, PLAYWRIGHTS_OWN,
         "hands the file to Playwright's handle of the marked input, whose frame Playwright finds likewise"),
    ),
    *_sites(
        PAGES_WORLD_PAGE,
        ("browser/services/bot_challenge.py", "BrowserBotChallengeService.check", "session.page.evaluate",
         "CHALLENGE_PROBE_SCRIPT", 1, "da0905f34327", "reads the page's own title, text and frame addresses"),
        (_GATEWAY, "McpToolGateway._eval_js", "session.page.evaluate", "payload.expression", 1, ANY_SCRIPT,
         "browser.eval_js: evaluates the caller's own expression"),
        ("tool_gateway/packs/dom.py", "register", "gateway._eval_js", None, 1, None,
         "registers that function as the handler of browser.eval_js"),
        (_GATEWAY, "McpToolGateway._set_local_storage", "session.page.evaluate", "script", 1, ANY_SCRIPT,
         "browser.set_local_storage: writes one key of the page's own storage"),
        ("tool_gateway/packs/storage.py", "register", "gateway._set_local_storage", None, 1, None,
         "registers that function as the handler of browser.set_local_storage"),
        ("cdp/passthrough.py", "CDPPassthrough._read_element", '"Runtime.evaluate"', None, 2, ANY_SCRIPT,
         "element intelligence: lists the inline handler names, and the asset references, of the element a caller's "
         "selector names"),
        ("cdp/passthrough.py", "CDPPassthrough.get_element_intelligence", "self._read_element", None, 1, None,
         "calls that function with the selector"),
        ("browser_scripts.py", "apply_stealth", '"add_init_script"', None, 1, None,
         "looks up the call that installs an init script, on a page or a context"),
        ("browser_scripts.py", "apply_stealth", "add_init_script", "STEALTH_INIT_SCRIPT", 1, "5b63988fff9f",
         "installs the stealth init script, which runs in each new document before the page's own scripts"),
        ("browser_scripts.py", "apply_stealth", "add_init_script", None, 1, None,
         "asks whether what it was given has that call"),
        ("stealth/fingerprint.py", "apply_fingerprint", "context.add_init_script", "config.init_script()", 1, ANY_SCRIPT,
         "installs a session's fingerprint init script, likewise"),
        ("startup/extensions.py", "on_session_created", "apply_fingerprint", None, 1, None,
         "calls that function with a new session's context"),
        ("stealth/__init__.py", MODULE_LEVEL, '"apply_fingerprint"', None, 1, None, "exports that function"),
        ("browser/services/session_creation.py", "SessionCreation.create", "context.tracing", None, 1, PLAYWRIGHTS_OWN,
         "starts a trace of the context where ENABLE_TRACING is on: Playwright takes the trace's snapshots with a "
         "script of its own in each document"),
        (_OBSERVATION, "BrowserObservationService.stop_trace_recording", "session.context.tracing", None, 1, None,
         "stops that trace and saves it"),
    ),
    *_sites(
        CONTROLLERS_WORLD,
        ("browser/element_world.py", "PageWorld._call", '"createIsolatedWorld"', None, 1, None,
         "asks Chromium for the page's isolated world, on every call"),
        ("browser/element_world.py", "PageWorld._call", '"callFunctionOn"', None, 1, None,
         "calls the declaration there, by the execution context Chromium answered with"),
        ("browser/element_world.py", "PageWorld._closed_root_of", '"createIsolatedWorld"', None, 1, None,
         "asks Chromium for the page's isolated world"),
        ("browser/element_world.py", "PageWorld._closed_root_of", '"callFunctionOn"', None, 1, None,
         "calls the finder there, by the execution context Chromium answered with"),
        (_TARGET, "ElementTarget.wait_until_actionable", "self.evaluate", None, 1, None, _ISOLATED),
        (_TARGET, "ElementTarget.pointer_rect", "self.evaluate", None, 1, None, _ISOLATED),
        (_TARGET, "ElementTarget.cover_at", "self.evaluate", None, 1, None, _ISOLATED),
        (_TARGET, "ElementTarget.focus", "self.evaluate", None, 1, None, _ISOLATED),
        (_TARGET, "ElementTarget.has_focus", "self.evaluate", None, 1, None, _ISOLATED),
        (_TARGET, "ElementTarget.hold_field", "self.evaluate", None, 1, None, _ISOLATED),
        (_TARGET, "ElementTarget.release_field", "self.evaluate", None, 1, None, _ISOLATED),
        (_TARGET, "ElementTarget.select_option", "self.evaluate", None, 1, None, _ISOLATED),
        (_TARGET, "ElementTarget.set_input_files", "self.evaluate", None, 1, None, _ISOLATED),
        (_TARGET, "ElementTarget._delivery", "self.evaluate", None, 1, None, _ISOLATED),
        (_TARGET, "ElementTarget._require_marked_alone", "self.evaluate", None, 1, None, _ISOLATED),
        ("browser/click_target.py", "read_click_target", "element_ids.evaluate", None, 1, None, _ISOLATED),
        ("browser/click_target.py", "same_element_at", "element_ids.evaluate", None, 1, None, _ISOLATED),
        ("browser/click_target.py", "refuse_press_not_asked_about", "element_ids.evaluate", None, 1, None, _ISOLATED),
        (_ACTIONS, f"{_SERVICE}._named_fields", "element.evaluate", None, 1, None, f"an ElementTarget's: {_ISOLATED}"),
        ("browser/services/uploads.py", "BrowserUploadService.upload.operation", "element.set_input_files", None, 1, None,
         "an ElementTarget's own method of that name, whose uses are listed at ElementTarget.set_input_files"),
        (_OBSERVATION, "BrowserObservationService._read_observation", "self.manager.element_ids.evaluate", None, 1, None,
         _ISOLATED),
        (_OBSERVATION, "BrowserObservationService._read_observation.read_dom", "self.manager.element_ids.evaluate", None, 1,
         None, _ISOLATED),
        (_OBSERVATION, "BrowserObservationService.page_summary", "self.manager.element_ids.evaluate", None, 1, None,
         _ISOLATED),
        ("tool_gateway/drag.py", "_bring_element_ends_into_view", "manager.element_ids.evaluate", None, 2, None, _ISOLATED),
        ("tool_gateway/drag.py", "_stop_watching_quietly", "manager.element_ids.evaluate", None, 1, None, _ISOLATED),
        ("tool_gateway/drag.py", "_view", "manager.element_ids.evaluate", None, 1, None, _ISOLATED),
        (_GATEWAY, "McpToolGateway._read_in_world", "self.manager.element_ids.evaluate", None, 1, None, _ISOLATED),
        (_GATEWAY, "McpToolGateway._find_elements_read", "element_ids.evaluate", None, 1, None, _ISOLATED),
        (_GATEWAY, "McpToolGateway._find_elements_read", "evaluate", None, 1, None,
         "awaits that call, kept under this name"),
    ),
    *_sites(
        OWN_PAGE,
        (_PREFETCH, "_set_pref.evaluate", '"Runtime.evaluate"', None, 1, None,
         "sends the expression its caller names to the browser's own settings tab, which the controller opens, reads "
         "and closes: the next three rows name it"),
        (_PREFETCH, "_set_pref", "evaluate", "_READY", 1, "8ebf955cc0ad", "asks whether the settings page has loaded"),
        (_PREFETCH, "_set_pref", "evaluate", "_GET", 2, "ad35dcd807ea",
         "reads the browser's prefetch preference, before and after it is set"),
        (_PREFETCH, "_set_pref", "evaluate", "_SET", 1, "f15a9cc8ac75", "sets that preference"),
        ("routes/system.py", "_render_fixture", "page.set_content", "fixture_html", 1, None,
         "writes the markup its caller names into the deep-health probe's own page: the next row names it"),
        ("routes/system.py", "run_deep_health_probe", "_render_fixture", "fixture_html", 1, "0fefe3164b8d",
         "names that markup, _DEEP_HEALTH_HTML, which holds no script"),
        ("routes/system.py", "_new_context", "browser.new_context", None, 1, None,
         "the deep-health probe's own context: one page of that markup, read by attribute and by text, then closed"),
        ("routes/system.py", "_render_fixture", "context.new_page", None, 1, None, _A_PAGE),
    ),
    *_sites(
        NO_BROWSER,
        ("mesh/delegation.py", "DelegationManager.receive_inbound", "self._policy.evaluate", None, 1, None, _SAME_NAME),
        ("middleware/http.py", "install_controller_http_middleware.enforce_rate_limits", "rate_limiter.evaluate", None, 1,
         None, _SAME_NAME),
        ("routes/share.py", "create_share_router.shared_observe", "poll_limiter.evaluate", None, 1, None, _SAME_NAME),
        ("routes/share.py", "create_share_router.shared_session_view", '"<script"', None, 1, None, _SERVED),
        ("routes/extensions/dashboard_html.py", MODULE_LEVEL, '"<script"', None, 1, None, _SERVED),
        ("docs_pages.py", MODULE_LEVEL, '"<script"', None, 1, None,
         "a pattern that finds the inline scripts of the controller's own documentation pages"),
    ),
    *_sites(
        SESSION_PAGES,
        ("browser/services/session_creation.py", "SessionCreation.create", "browser.new_context", None, 1, None,
         "a session's context: where stealth is on, its init script goes on the context before the first page"),
        ("browser/services/sessions.py", "BrowserSessionService.enable_shadow_browse", "headed_browser.new_context", None, 1,
         None, "a shadow session's context, set up as a session's is"),
        ("browser/services/session_creation.py", "SessionCreation.create", "context.new_page", None, 1, None, _A_PAGE),
        ("browser/services/sessions.py", "BrowserSessionService.enable_shadow_browse", "context.new_page", None, 1, None,
         _A_PAGE),
        ("browser/services/tabs.py", "BrowserTabService.open", "session.context.new_page", None, 1, None,
         "opens a tab in the session's context"),
        ("browser/services/uploads.py", "BrowserUploadService.upload.operation", "locator.set_input_files", None, 1, None,
         "hands the file to the input a selector finds, which Playwright does from its own isolated world"),
    ),
]  # fmt: skip


@cache
def _application() -> list[_Module]:
    return _parsed(APP)


def strings() -> list[str]:
    """Every string and bytes literal under app/, docstrings aside."""
    return [text for module in _application() for _, text in module.strings]


@cache
def found() -> tuple[tuple[Found, ...], dict[Found, list[Found]]]:
    """`read` of the application, once. What SITES places in the controller's world is not followed as a carrier:
    what such a call passes first is the page. Every use of a function with an ANY_SCRIPT entry is read."""
    isolated = frozenset((site.path, site.function, site.use) for site in SITES if site.world == CONTROLLERS_WORLD)
    any_script = frozenset(site.function.rpartition(".")[2] for site in SITES if site.pin == ANY_SCRIPT)
    uses, callers = _read(_application(), isolated, any_script)
    return tuple(uses), callers


def text_of(site: Site) -> str:
    """The one text an entry's script names in its module: a string written in place, a module-level name that holds
    one as the module is imported, or a local name its function binds once, to such a name."""
    node = ast.parse(site.script or "", mode="eval").body
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    imported = _imported(site.path)
    name = site.script
    if not hasattr(imported, str(name)):
        module = next(module for module in _application() if module.path == site.path)
        bound = [
            assigned.value
            for assigned in ast.walk(module.tree)
            if isinstance(assigned, ast.Assign)
            and [ast.unparse(target) for target in assigned.targets] == [name]
            and module.function_of(assigned) == site.function
        ]
        name = bound[0].id if len(bound) == 1 and isinstance(bound[0], ast.Name) else None
    text = getattr(imported, str(name), None)
    if not isinstance(text, str):
        raise ValueError(f"app/{site.path} in {site.function}: {site.use}({site.script}) names no one fixed text")
    return text


def _imported(path: str) -> Any:
    return importlib.import_module("app." + path.removesuffix(".py").removesuffix("/__init__").replace("/", "."))


def _shape(node: Any) -> str:
    """A syntax tree as text that stays the same whichever Python parses it: each node's type and the fields that
    hold something, without places in the file."""
    if isinstance(node, ast.AST):
        fields = [
            f"{name}={_shape(value)}" for name, value in ast.iter_fields(node) if value is not None and value != []
        ]
        return f"{type(node).__name__}({', '.join(fields)})"
    if isinstance(node, list):
        return f"[{', '.join(map(_shape, node))}]"
    return repr(node)


def source_digest(path: str, function: str) -> str:
    """The pin of a function's source: the digest of its syntax tree (not of its comments or layout), with the text
    of each module-level string it names, as its module is imported."""
    module = next(module for module in _application() if module.path == path)
    [node] = [
        node
        for node in ast.walk(module.tree)
        if isinstance(node, _FUNCTIONS)
        and f"{module.function_of(node)}.{node.name}".removeprefix(f"{MODULE_LEVEL}.") == function
    ]
    imported = _imported(path)
    texts = sorted(
        f"{name.id} = {value!r}"
        for name in ast.walk(node)
        if isinstance(name, ast.Name) and isinstance(value := getattr(imported, name.id, None), str)
    )
    return digest("\n".join([_shape(node), *dict.fromkeys(texts)]))


# The source of each function an ANY_SCRIPT entry is in, and of each function listed here that such an entry takes
# its script's text from, by `source_digest`: a change to a template there is a change to its digest here.
SOURCES = {
    (_GATEWAY, "McpToolGateway._eval_js"): "085db9f86cde",
    (_GATEWAY, "McpToolGateway._set_local_storage"): "577d5c23269d",
    ("cdp/passthrough.py", "CDPPassthrough._read_element"): "cdc179a98b31",
    ("stealth/fingerprint.py", "apply_fingerprint"): "cad430470385",
    ("stealth/fingerprint.py", "FingerprintConfig.init_script"): "52566640035b",
}


def allowances(
    uses: tuple[Found, ...] | list[Found], callers: dict[Found, list[Found]], sites: list[Site]
) -> dict[tuple[str, str], frozenset[tuple[str, str]]]:
    """What each function (module, function) may send outside the controller's world, by `sites`: each a kind of
    message with a pin. Only the entries of the SENDING classes count, each for the messages its use sends by and
    with its own pin. An entry that hands a parameter on takes the pins of the entries of those classes where its
    callers name the script, and those entries allow nothing in their own functions."""
    held, _ = holdings(uses, sites)
    holder = {use: site for site, uses_held in held.items() for use in uses_held if site.world in SENDING}
    naming = {use for calls in callers.values() for use in calls}

    def pins(site: Site, use: Found) -> set[str]:
        if site.pin is not None:
            return {site.pin}
        return {pin for caller in callers.get(use, ()) if caller in holder and (pin := holder[caller].pin) is not None}

    may: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for use, site in holder.items():
        sends = set() if use in naming else {(kind, pin) for kind in use.kinds for pin in pins(site, use)}
        if sends:
            may.setdefault((site.path, site.function), set()).update(sends)
    return {function: frozenset(sends) for function, sends in may.items()}


@cache
def _allowances() -> dict[tuple[str, str], frozenset[tuple[str, str]]]:
    return allowances(*found(), SITES)


def allowed(path: str, function: str) -> frozenset[tuple[str, str]]:
    """What `function` of the module `path` may send outside the controller's world, by SITES (`allowances`). The
    pins are the table's: a name that holds another text by the time a script is sent changes nothing here."""
    return _allowances().get((path, function), frozenset())
