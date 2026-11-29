"""
cdp.passthrough — CDP element intelligence extractor and safe passthrough proxy.

get_element_intelligence() returns computed styles, DOM tree, event listeners,
animations, and asset references for a given CSS selector.

raw_cdp_command() is a constrained passthrough for trusted CDP commands.
"""

from __future__ import annotations

import asyncio
import contextlib
import fnmatch
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from .. import pii_secret_fields
from ..browser_scripts import AB_ATTR_MAX, AB_MAX_ATTRIBUTES, ELEMENT_ASSETS_SCRIPT, cap_text, cap_url
from ..pii_secret_fields import FIELD_ATTRIBUTES
from ..utils import error_text_for_log, quoted_for_log

logger = logging.getLogger(__name__)

# How long one DOM/CSS agent enable or disable may take. CSS.enable waits for the page's stylesheets to load.
CDP_AGENT_TIMEOUT_SECONDS = 5.0

# Attributes whose value is an address: capped like a URL, with the marker.
_URL_ATTRIBUTES = frozenset(
    ["href", "src", "srcset", "action", "formaction", "poster", "data", "cite", "background", "ping", "xlink:href"]
)


def _capped_attributes(pairs: list[str]) -> dict[str, str]:
    """The element's attributes as a dict, bounded: a page can write any number of them, megabytes long."""
    names, values = pairs[::2], pairs[1::2]
    return {
        cap_text(name, AB_ATTR_MAX): cap_url(value) if name.lower() in _URL_ATTRIBUTES else cap_text(value, AB_ATTR_MAX)
        for name, value in list(zip(names, values))[:AB_MAX_ATTRIBUTES]
    }


# Commands allowed through the raw CDP passthrough.
#
# This list is the security boundary of /sessions/{id}/cdp/raw, so it may only
# contain *read-only introspection*. Two entries did not belong and were removed
# (reported privately, 2026-06-17):
#
#   Runtime.evaluate   — runs arbitrary JavaScript in the page context. Since
#                        sessions reuse stored auth profiles, that is cookie
#                        theft and acting as the logged-in user on every site a
#                        profile is authenticated to, plus fetch()-based SSRF to
#                        internal and cloud-metadata addresses, bypassing the
#                        navigation allowlist entirely. An allowlist advertised
#                        as safe cannot contain arbitrary code execution.
#   Network.getCookies — returns cookies for all origins, including HttpOnly
#                        ones, which is the credential material directly.
#
# Removing them does not affect internal element intelligence, which issues
# Runtime.evaluate against the CDP session directly rather than through
# raw_cdp_command, nor browser.eval_js, which uses Playwright's page.evaluate.
# Callers that genuinely need scripted evaluation should use browser.eval_js,
# which is governed and auditable.
_ALLOWED_CDP_COMMANDS = frozenset(
    [
        "DOM.getDocument",
        "DOM.querySelector",
        "DOM.getAttributes",
        "DOM.getBoxModel",
        "CSS.getComputedStyleForNode",
        "CSS.getMatchedStylesForNode",
        "Animation.getPlaybackRate",
        "Performance.getMetrics",
        "Page.getLayoutMetrics",
        "Accessibility.getFullAXTree",
    ]
)

# The parameters each allowed command takes, by name and JSON type, all of them scalars; a command missing here
# takes none. Anything else is refused before it reaches the browser (NAV-31): params went to it as they came.
_ALLOWED_CDP_PARAMS: dict[str, dict[str, type]] = {
    "DOM.getDocument": {"depth": int, "pierce": bool},
    "DOM.querySelector": {"nodeId": int, "selector": str},
    "DOM.getAttributes": {"nodeId": int},
    "DOM.getBoxModel": {"nodeId": int, "backendNodeId": int, "objectId": str},
    "CSS.getComputedStyleForNode": {"nodeId": int},
    "CSS.getMatchedStylesForNode": {"nodeId": int},
    "Accessibility.getFullAXTree": {"depth": int, "frameId": str},
}
_JSON_TYPE_NAMES = {int: "an integer", bool: "true or false", str: "a string"}


class CDPParamsError(ValueError):
    """A raw command's params are not the ones it takes: the route answers 422 with this message."""


def _check_params(method: str, params: Any) -> None:
    if not isinstance(params, dict):
        raise CDPParamsError("params must be an object")
    taken = _ALLOWED_CDP_PARAMS.get(method, {})
    for name, value in params.items():
        kind = taken.get(name)
        if kind is None:
            shown = cap_text(str(name), AB_ATTR_MAX)
            raise CDPParamsError(f"{method} does not take {shown!r}; it takes {sorted(taken) or 'no parameters'}")
        # By the exact type: True is an int to Python, and a depth of True is no depth.
        if type(value) is not kind:
            raise CDPParamsError(f"{method}'s {name!r} must be {_JSON_TYPE_NAMES[kind]}")


# The attributes a node's pairs are read for, by their names in any case: where its value attributes are, and what
# those of FIELD_ATTRIBUTES hold.
_READ_ATTRIBUTES = frozenset({"value", *FIELD_ATTRIBUTES})

# Deterministic structural caps on raw CDP DOM inspection: high enough that ordinary large pages (5,000+ inputs)
# stay 100% intact, while hostile DOMs (or single-node multi-namespace attribute floods) fail closed by blanking
# remaining input values once either cap is reached.
MAX_CDP_DOM_NODES = 25_000
MAX_CDP_ATTR_CHECKS = 200_000


def _fail_closed_dom_result(result: Any) -> None:
    """Clear the entire CDP DOM result in place on structural cap overflow so no unread `contentDocument`,
    `templateContent`, `shadowRoots`, or descendant input can retain an uninspected secret."""
    if isinstance(result, dict):
        result.clear()
        result["truncated"] = True
    elif isinstance(result, list):
        result.clear()


def _blank_node_values(root: dict[str, Any], *, max_steps: int = MAX_CDP_DOM_NODES) -> bool:
    """Blank every `nodeValue` under `root`. Returns False if `max_steps` is exceeded."""
    stack: list[Any] = [root]
    steps = 0
    while stack:
        steps += 1
        if steps > max_steps:
            return False
        value = stack.pop()
        if isinstance(value, list):
            stack.extend(value)
        elif isinstance(value, dict):
            if isinstance(value.get("nodeValue"), str):
                value["nodeValue"] = ""
            stack.extend(value.values())
    return True


def _blank_typed_passwords(result: Any) -> None:
    """Blank, in place, what a secret field holds in a DOM read's result (NAV-31).

    With ``pierce``, DOM.getDocument returns each input's user-agent shadow root, whose text is what was typed into
    it. That text and the field's value attribute are blanked for every element whose attributes read as a secret
    field's (`password`, `pin`, `cvv`, `one-time-code`, etc.); every other field keeps what it holds. Bounded by
    `MAX_CDP_DOM_NODES` and `MAX_CDP_ATTR_CHECKS` (counting every node, list item, and attribute pair visited):
    if either structural cap is exceeded on a hostile DOM or attribute flood, the entire result is cleared fail-closed
    immediately so no unread `contentDocument`, `templateContent`, or descendant can escape inspection.
    """
    nodes_seen = 0
    attr_checks = 0
    stack: list[Any] = [result]
    while stack:
        value = stack.pop()
        if isinstance(value, list):
            nodes_seen += len(value)
            if nodes_seen > MAX_CDP_DOM_NODES:
                _fail_closed_dom_result(result)
                return
            stack.extend(value)
            continue
        if not isinstance(value, dict):
            continue
        nodes_seen += 1
        if nodes_seen > MAX_CDP_DOM_NODES:
            _fail_closed_dom_result(result)
            return
        attributes = value.get("attributes")
        values: list[int] = []
        named: list[Any] = []
        if isinstance(attributes, list):
            for index in range(1, len(attributes), 2):
                attr_checks += 1
                if attr_checks > MAX_CDP_ATTR_CHECKS:
                    _fail_closed_dom_result(result)
                    return
                name = str(attributes[index - 1]).lower()
                if name in _READ_ATTRIBUTES:
                    if name == "value":
                        values.append(index)
                    else:
                        named.append(attributes[index])
        roots = [
            root
            for root in value.get("shadowRoots") or ()
            if isinstance(root, dict) and root.get("shadowRootType") == "user-agent"
        ]
        if values or roots:
            is_secret = False
            seen_values: set[str] = set()
            for raw in named:
                if not raw:
                    continue
                text = str(raw)
                if not text or text in seen_values:
                    continue
                seen_values.add(text)
                if pii_secret_fields.names_a_secret(text):
                    is_secret = True
                    break
            if is_secret:
                for index in values:
                    attributes[index] = ""
                for root in roots:
                    if not _blank_node_values(root, max_steps=MAX_CDP_DOM_NODES):
                        _fail_closed_dom_result(result)
                        return
        for key, child in value.items():
            if key != "attributes" and isinstance(child, (dict, list)):
                stack.append(child)


# Domains allowed for element extraction (empty = all allowed)
_ALLOWED_DOMAINS: list[str] = []


def _domain_allowed(url: str) -> bool:
    if not _ALLOWED_DOMAINS:
        return True
    for pattern in _ALLOWED_DOMAINS:
        if fnmatch.fnmatch(url, pattern):
            return True
    return False


class CDPPassthrough:
    """
    Wraps a Playwright CDPSession to provide element intelligence
    and a safe subset of raw CDP commands.
    """

    def __init__(self, cdp_session: "CDPSession", page: "Page | None" = None) -> None:  # noqa: F821
        self._cdp = cdp_session
        # The page the CDP session is attached to; CDP sessions are per page.
        self.page = page
        self._agents_lock = asyncio.Lock()
        # Disables running after a cancelled read; held here so the tasks are not collected mid-run.
        self._background_tasks: set[asyncio.Task[None]] = set()

    async def detach(self) -> None:
        try:
            await self._cdp.detach()
        except Exception as exc:
            logger.debug("cdp session detach failed (page likely closed): %s", error_text_for_log(exc))

    @contextlib.asynccontextmanager
    async def _css_agents(self) -> AsyncIterator[None]:
        """
        The DOM and CSS agents, on for the length of one read. CSS.* calls fail until CSS.enable has run, and CSS.enable
        needs DOM.enable first. Left on, the CSS agent streams stylesheet events for the life of this cached session,
        so it is switched off again, and a switch that fails on a closed page is only logged. The DOM agent is left as
        DOM.getDocument leaves it: DOM.disable discards every node id the client holds, among them the node_id a read
        returns and the ones a raw chain still means to use. One read at a time: a second read's disable would turn the
        CSS agent off under the first.

        A cancelled read (the route's time limit) does not wait for the disable, which can take as long as a page that
        does not answer: the disable runs in the background, which also keeps the lock until it is done.
        """
        await self._agents_lock.acquire()
        handed_off = False
        try:
            try:
                await self._send_bounded("DOM.enable")
                await self._send_bounded("CSS.enable")
                yield
            except asyncio.CancelledError:
                handed_off = True
                task = asyncio.get_running_loop().create_task(self._disable_css_then_unlock())
                self._background_tasks.add(task)
                task.add_done_callback(self._background_tasks.discard)
                raise
        finally:
            if not handed_off:
                await self._disable_css_then_unlock()

    async def _disable_css_then_unlock(self) -> None:
        try:
            await self._send_bounded("CSS.disable")
        except Exception as exc:
            logger.debug("cdp CSS.disable failed (page likely closed): %s", error_text_for_log(exc))
        finally:
            self._agents_lock.release()

    async def _send_bounded(self, method: str) -> None:
        await asyncio.wait_for(self._cdp.send(method), CDP_AGENT_TIMEOUT_SECONDS)

    async def get_element_intelligence(self, selector: str) -> dict[str, Any]:
        """Element data for a CSS selector (see _read_element), with the DOM and CSS agents on for the read only."""
        try:
            async with self._css_agents():
                return await self._read_element(selector)
        except Exception as exc:
            # The selector is the caller's, and the error the browser's: quoted and cut.
            logger.warning(
                "cdp.element_intelligence error selector=%s: %s", quoted_for_log(selector), error_text_for_log(exc)
            )
            return {"error": "cdp_element_intelligence_failed", "selector": selector}

    async def _read_element(self, selector: str) -> dict[str, Any]:
        """
        Return rich element data for a CSS selector:
        - Computed styles (relevant subset)
        - Bounding box
        - DOM attributes
        - Event listener types (not handlers, for privacy)
        - Active CSS animations
        - Asset references (src, href, background-image URLs)
        """
        try:
            # Get document node
            doc = await self._cdp.send("DOM.getDocument", {"depth": 1})
            doc_node_id = doc["root"]["nodeId"]

            # Find element
            result = await self._cdp.send(
                "DOM.querySelector",
                {
                    "nodeId": doc_node_id,
                    "selector": selector,
                },
            )
            node_id = result.get("nodeId", 0)
            if node_id == 0:
                return {"error": f"Selector not found: {quoted_for_log(selector)}"}

            # Gather data in parallel conceptually (sequential here for clarity)
            attrs_raw = await self._cdp.send("DOM.getAttributes", {"nodeId": node_id})
            # As a raw DOM read is (NAV-31, review of c5): a password field's value attribute is blanked.
            _blank_typed_passwords(attrs_raw)
            attrs = _capped_attributes(attrs_raw["attributes"])

            box_model = await self._cdp.send("DOM.getBoxModel", {"nodeId": node_id})
            box = box_model.get("model", {})

            computed = await self._cdp.send("CSS.getComputedStyleForNode", {"nodeId": node_id})
            # Filter to useful style properties
            _STYLE_KEYS = {
                "display",
                "visibility",
                "opacity",
                "position",
                "z-index",
                "width",
                "height",
                "color",
                "background-color",
                "font-size",
                "cursor",
                "pointer-events",
                "overflow",
            }
            styles = {
                prop["name"]: prop["value"] for prop in computed.get("computedStyle", []) if prop["name"] in _STYLE_KEYS
            }

            # The selector goes into JavaScript source, so it is encoded as a JS
            # string literal. It was embedded with Python's repr(), which is not
            # one: it writes non-printable astral characters as \U0001xxxx, an
            # escape JavaScript does not have, so the page queried a different
            # selector than the one DOM.querySelector just matched.
            selector_literal = json.dumps(selector)

            # Event listeners via Runtime.evaluate (type names only)
            listeners_result = await self._cdp.send(
                "Runtime.evaluate",
                {
                    "expression": f"""
                    (function() {{
                        const el = document.querySelector({selector_literal});
                        if (!el) return [];
                        const events = [];
                        // We can only detect inline handlers without getEventListeners (Chrome DevTools only)
                        const attrs = el.attributes;
                        for (let i = 0; i < attrs.length; i++) {{
                            if (attrs[i].name.startsWith('on')) events.push(attrs[i].name.slice(2));
                        }}
                        return events;
                    }})()
                """,
                    "returnByValue": True,
                },
            )
            listener_types = [
                cap_text(name, AB_ATTR_MAX) for name in listeners_result.get("result", {}).get("value", [])
            ][:AB_MAX_ATTRIBUTES]

            # Asset references
            asset_result = await self._cdp.send(
                "Runtime.evaluate",
                {
                    "expression": ELEMENT_ASSETS_SCRIPT.replace("__SELECTOR__", selector_literal),
                    "returnByValue": True,
                },
            )
            assets = asset_result.get("result", {}).get("value", {})

            return {
                "selector": selector,
                "node_id": node_id,
                "attributes": attrs,
                "bounding_box": {
                    "width": box.get("width"),
                    "height": box.get("height"),
                    "content": box.get("content"),
                },
                "computed_styles": styles,
                "event_listener_types": listener_types,
                "assets": {k: cap_url(v) for k, v in assets.items() if v and v != "none"},
            }

        except Exception as exc:
            logger.warning(
                "cdp.element_intelligence error selector=%s: %s", quoted_for_log(selector), error_text_for_log(exc)
            )
            return {"error": "cdp_element_intelligence_failed", "selector": selector}

    async def raw_cdp_command(self, method: str, params: dict[str, Any] = None) -> dict[str, Any]:
        """
        Execute a raw CDP command from the allowlist.
        Raises ValueError for disallowed commands.
        """
        params = {} if params is None else params
        if not isinstance(method, str) or method not in _ALLOWED_CDP_COMMANDS:
            # Quoted and cut, as an unknown MCP method is named: the caller's own text, as long as its body.
            raise ValueError(
                f"CDP command {quoted_for_log(method)} is not in the allowed list. "
                f"Allowed: {sorted(_ALLOWED_CDP_COMMANDS)}"
            )
        _check_params(method, params)
        try:
            if method.startswith("CSS."):
                async with self._css_agents():
                    return await self._cdp.send(method, params)
            result = await self._cdp.send(method, params)
        except Exception as exc:
            # The method is one of the allowlist's; the error is the browser's.
            logger.warning("cdp.raw_command error method=%r: %s", method, error_text_for_log(exc))
            return {"error": "cdp_command_failed", "method": method}
        if method.startswith("DOM."):
            _blank_typed_passwords(result)
        return result

    @classmethod
    async def from_page(cls, page: "Page") -> "CDPPassthrough":  # noqa: F821
        """Create a CDPPassthrough attached to a Playwright Page."""
        cdp_session = await page.context.new_cdp_session(page)
        return cls(cdp_session, page)
