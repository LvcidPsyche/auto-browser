"""Real Chromium tests for AGENT_IDENTITY across navigation, redirects, tabs, popups, forks, and shadow sessions."""

from __future__ import annotations

import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.browser.launch_flags import STORAGE_PARTITIONING_ON
from app.browser_manager import BrowserManager
from tests._chromium import chromium_executable, requires_chromium
from tests._regular_user import regular_user
from tests.test_browser_manager_create_session import _settings


class _UaProbeServer:
    def __init__(self) -> None:
        self.seen_ua: dict[str, str | None] = {}
        seen_ua = self.seen_ua

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                tag = self.path.lstrip("/") or "root"
                seen_ua[tag] = self.headers.get("User-Agent")
                if tag == "redirect":
                    self.send_response(302)
                    self.send_header("Location", "/landed")
                    self.end_headers()
                    return
                body = b"<!doctype html><html><head><title>ua</title></head><body>ok</body></html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self.port = self._server.server_address[1]

    def url(self, tag: str) -> str:
        return f"http://127.0.0.1:{self.port}/{tag}"

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


@requires_chromium
class AgentIdentityChromiumTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.server = _UaProbeServer()
        self.server.start()
        self.settings = _settings(Path(self.tmp.name))
        self.settings.allowed_hosts = "127.0.0.1,localhost"
        self.settings.max_sessions = 4
        self.settings.shadow_browse_enabled = True
        self.settings.agent_identity = "ops-agent-1"
        self.settings.human_like_input = False
        self.manager = BrowserManager(self.settings)
        self.manager.audit.append = AsyncMock()
        self.manager._persist_session = AsyncMock()
        self.manager._settle = AsyncMock()
        self.manager._maybe_provision_session_tunnel = AsyncMock()

    async def asyncTearDown(self) -> None:
        self.server.stop()
        self.tmp.cleanup()

    async def test_agent_identity_token_appears_across_all_surfaces_and_redirects(self) -> None:
        from playwright.async_api import async_playwright

        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(
                executable_path=chromium_executable(),
                headless=True,
                args=[STORAGE_PARTITIONING_ON],
            )
            shadow_browsers: list = []

            async def _launch_headless(**kwargs):
                shadow_browser = await playwright.chromium.launch(
                    executable_path=chromium_executable(),
                    headless=True,
                    args=kwargs.get("args", []),
                )
                shadow_browsers.append(shadow_browser)
                return shadow_browser

            self.manager.playwright = SimpleNamespace(chromium=SimpleNamespace(launch=_launch_headless))  # type: ignore[assignment]
            self.manager._acquire_session_browser = AsyncMock(return_value=(browser, None))  # type: ignore[method-assign]

            bare_ctx = None
            session_ids: list[str] = []
            try:
                bare_ctx = await browser.new_context()
                bare_page = await bare_ctx.new_page()
                await bare_page.goto(self.server.url("bare"), wait_until="domcontentloaded")
                bare_ua = await bare_page.evaluate("() => navigator.userAgent")
                expected_ua = f"{bare_ua} Agent/ops-agent-1"

                # 1. First navigation
                created = await self.manager.create_session(name="primary", start_url=self.server.url("first"))
                primary_id = created["id"]
                session_ids.append(primary_id)
                primary = self.manager.sessions[primary_id]
                self.assertEqual(self.server.seen_ua.get("first"), expected_ua)
                self.assertEqual(await primary.page.evaluate("() => navigator.userAgent"), expected_ua)

                # 2. Redirect (both source hop and final destination)
                await primary.page.goto(self.server.url("redirect"), wait_until="domcontentloaded")
                self.assertEqual(self.server.seen_ua.get("redirect"), expected_ua)
                self.assertEqual(self.server.seen_ua.get("landed"), expected_ua)
                self.assertEqual(await primary.page.evaluate("() => navigator.userAgent"), expected_ua)

                # 3. New tab
                tab = await primary.context.new_page()
                await tab.goto(self.server.url("tab"), wait_until="domcontentloaded")
                self.assertEqual(self.server.seen_ua.get("tab"), expected_ua)
                self.assertEqual(await tab.evaluate("() => navigator.userAgent"), expected_ua)

                # 4. Popup
                popup_url = self.server.url("popup")
                async with primary.context.expect_page() as popup_info:
                    await primary.page.evaluate("(url) => { window.open(url); }", popup_url)
                popup = await popup_info.value
                await popup.wait_for_load_state("domcontentloaded")
                self.assertEqual(self.server.seen_ua.get("popup"), expected_ua)
                self.assertEqual(await popup.evaluate("() => navigator.userAgent"), expected_ua)

                # 5. Fork
                forked = await self.manager.fork_session(primary_id)
                fork_id = forked["id"]
                session_ids.append(fork_id)
                fork_session = self.manager.sessions[fork_id]
                await fork_session.page.goto(self.server.url("fork"), wait_until="domcontentloaded")
                self.assertEqual(self.server.seen_ua.get("fork"), expected_ua)
                self.assertEqual(await fork_session.page.evaluate("() => navigator.userAgent"), expected_ua)

                # 6. Shadow session
                with regular_user():
                    shadow = await self.manager.enable_shadow_browse(primary_id)
                shadow_id = shadow["shadow_session_id"]
                session_ids.append(shadow_id)
                shadow_session = self.manager.sessions[shadow_id]
                await shadow_session.page.goto(self.server.url("shadow"), wait_until="domcontentloaded")
                self.assertEqual(self.server.seen_ua.get("shadow"), expected_ua)
                self.assertEqual(await shadow_session.page.evaluate("() => navigator.userAgent"), expected_ua)

                # 7. Explicit user_agent with token succeeds; without token is refused
                with self.assertRaises(ValueError):
                    await self.manager.create_session(name="missing-token", user_agent="Plain/1.0")

                explicit_ua = "CustomClient/2.0 Agent/ops-agent-1"
                explicit = await self.manager.create_session(
                    name="explicit",
                    start_url=self.server.url("explicit"),
                    user_agent=explicit_ua,
                )
                session_ids.append(explicit["id"])
                explicit_session = self.manager.sessions[explicit["id"]]
                self.assertEqual(self.server.seen_ua.get("explicit"), explicit_ua)
                self.assertEqual(await explicit_session.page.evaluate("() => navigator.userAgent"), explicit_ua)
            finally:
                for sid in reversed(session_ids):
                    session = self.manager.sessions.pop(sid, None)
                    if session is not None:
                        try:
                            await session.context.close()
                        except Exception:
                            pass
                if bare_ctx is not None:
                    await bare_ctx.close()
                for sb in shadow_browsers:
                    await sb.close()
                await browser.close()


if __name__ == "__main__":
    unittest.main()
