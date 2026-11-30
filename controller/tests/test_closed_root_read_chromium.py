"""The closed-shadow-root read (element_world.PageWorld.closed_shadow_root), in Chromium.

A closed shadow root shows the page nothing past its host, so no read in either world can tell an editing host that
takes its keys itself from one whose closed root holds a field that takes them. The browser can: `DOM.describeNode`,
over the page's own CDP session, names each shadow root a node has, and of what kind. The read finds its node in the
element ids' world by a type's hold, under the hold's nonce, by element_id and by selector alike (the node keys go to,
in a same-origin frame too), and answers None for a nonce no hold has, as it does for an error or no answer in time.
"""

from __future__ import annotations

import secrets
from pathlib import Path
from typing import Any

import pytest

from tests._chromium import requires_chromium
from tests.test_allowed_hosts_navigation import (  # noqa: F401 - _shared_chromium: that module's autouse browser
    _shared_chromium,
    browser_env,
)

pytestmark = [requires_chromium, pytest.mark.asyncio(loop_scope="module")]

WITHIN_MS = 1000
# An editor with no shadow root, one whose closed root shows its text through a slot, a text input (whose own root is
# the browser's, `user-agent`), and a component whose open shadow root holds an editor after a paragraph.
EDITORS = (
    '<div id="plain" contenteditable="true">plain</div>'
    '<div id="shut" contenteditable="true">closed</div><input id="text"><div id="host"></div><script>'
    "document.getElementById(`shut`).attachShadow({mode: `closed`}).innerHTML = `<slot></slot>`;"
    "document.getElementById(`host`).attachShadow({mode: `open`}).innerHTML ="
    " `<p>x</p><div id=inner contenteditable=true>inner</div>`;</script>"
)
PAGE = f"<title>f</title>{EDITORS}"
# The node a path of selectors names: the first in the document, each next one in the open shadow root of the last.
FIND = "(path) => path.slice(1).reduce((at, css) => at.shadowRoot.querySelector(css), document.querySelector(path[0]))"
NODES = {"plain": ["#plain"], "closed": ["#shut"], "text": ["#text"], "inner": ["#host", "#inner"]}
CLOSED = {"plain": False, "closed": True, "text": False, "inner": False}


async def _page(env: Any, path: str = "/f") -> Any:
    return env.manager.sessions[await env.create(path)].page


async def _closed(env: Any, page: Any, nonce: str) -> bool | None:
    return await env.manager.element_ids.closed_shadow_root(page, nonce, within_ms=WITHIN_MS)


async def test_the_read_answers_for_a_types_hold_by_element_id_and_by_selector(tmp_path: Path) -> None:
    async with browser_env(tmp_path, {"/f": PAGE}) as env:
        page = await _page(env)
        ids = env.manager.element_ids
        answers = {}
        for name, path in NODES.items():
            await page.evaluate(f"(path) => ({FIND})(path).focus()", path)
            element = ids.element(
                page, await ids.evaluate(page, f"(path, registry) => registry.issue(({FIND})(path))", path)
            )
            by_element_id, by_selector = secrets.token_hex(16), secrets.token_hex(16)
            await element.hold_field(by_element_id)
            await ids.focused_field(page).hold_field(by_selector, within_ms=WITHIN_MS)
            answers[name] = (await _closed(env, page, by_element_id), await _closed(env, page, by_selector))
            await element.release_field(by_element_id, within_ms=WITHIN_MS)
            await ids.focused_field(page).release_field(by_selector, within_ms=WITHIN_MS)
        released = await _closed(env, page, by_selector)

    assert answers == {name: (closed, closed) for name, closed in CLOSED.items()}
    assert released is None


async def test_a_read_by_a_nonce_no_hold_has_or_whose_hold_holds_no_node_answers_none(tmp_path: Path) -> None:
    async with browser_env(tmp_path, {"/f": PAGE}) as env:
        page = await _page(env)
        ids = env.manager.element_ids
        unknown = await _closed(env, page, "no-such-nonce")
        # A hold by element_id on an element focus is not in holds no node.
        element = ids.element(
            page, await ids.evaluate(page, f"(path, registry) => registry.issue(({FIND})(path))", ["#shut"])
        )
        nonce = secrets.token_hex(16)
        assert await element.hold_field(nonce) is None
        nothing_held = await _closed(env, page, nonce)
        await element.release_field(nonce, within_ms=WITHIN_MS)

    assert (unknown, nothing_held) == (None, None)


async def test_the_read_answers_for_a_hold_by_selector_in_a_same_origin_frame(tmp_path: Path) -> None:
    # The hold by selector goes on into the document of a frame focus is in, where the world can read it; the read
    # describes that frame's node over the page's own session.
    pages = {"/f": '<title>f</title><iframe id="fr" src="/in"></iframe>', "/in": f"<title>in</title>{EDITORS}"}
    async with browser_env(tmp_path, pages) as env:
        page = await _page(env)
        ids = env.manager.element_ids
        answers = {}
        for name in ("plain", "closed"):
            await page.frame_locator("#fr").locator(NODES[name][0]).focus()
            nonce = secrets.token_hex(16)
            read = await ids.focused_field(page).hold_field(nonce, within_ms=WITHIN_MS)
            answers[name] = (read["attributes"]["id"], await _closed(env, page, nonce))
            await ids.focused_field(page).release_field(nonce, within_ms=WITHIN_MS)

    assert answers == {"plain": ("plain", False), "closed": ("shut", True)}
