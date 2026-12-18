"""Managed sessions present identically to a bare Chromium context.

Compares the first page, a new tab, a popup, a forked session, and a shadow
session against a bare ``browser.new_context`` of the same Chromium binary,
with the real startup extension hooks registered via ``_register_session_hooks``.
"""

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
from app.startup.extensions import _register_session_hooks
from tests._chromium import chromium_executable, requires_chromium
from tests._regular_user import regular_user
from tests.test_browser_manager_create_session import _settings

PROBE_JS = """async () => {
  const canvas = document.createElement('canvas');
  canvas.width = 4;
  canvas.height = 4;
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = 'rgb(100, 120, 140)';
  ctx.fillRect(0, 0, 4, 4);
  const pixel = Array.from(ctx.getImageData(0, 0, 1, 1).data);
  const export1 = canvas.toDataURL();
  const export2 = canvas.toDataURL();

  const img = new Image();
  img.src = export1;
  await img.decode();
  const copy = document.createElement('canvas');
  copy.width = 4;
  copy.height = 4;
  const copyCtx = copy.getContext('2d');
  copyCtx.drawImage(img, 0, 0);
  const exportedPixel = Array.from(copyCtx.getImageData(0, 0, 1, 1).data);

  let webglVendor = null;
  let webglRenderer = null;
  try {
    const glCanvas = document.createElement('canvas');
    const gl = glCanvas.getContext('webgl') || glCanvas.getContext('experimental-webgl');
    if (gl) {
      const dbg = gl.getExtension('WEBGL_debug_renderer_info');
      if (dbg) {
        webglVendor = gl.getParameter(dbg.UNMASKED_VENDOR_WEBGL);
        webglRenderer = gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL);
      }
    }
  } catch (_) {}

  return {
    webdriver: navigator.webdriver,
    chromeRuntime: !!(window.chrome && window.chrome.runtime),
    colorDepth: screen.colorDepth,
    userAgent: navigator.userAgent,
    languages: Array.from(navigator.languages || []),
    pluginCount: navigator.plugins.length,
    hardwareConcurrency: navigator.hardwareConcurrency,
    deviceMemory: 'deviceMemory' in navigator ? navigator.deviceMemory : null,
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    navigatorOwnKeys: Object.getOwnPropertyNames(navigator).sort(),
    canvasPixel: pixel,
    canvasExportedPixel: exportedPixel,
    canvasExportStable: export1 === export2,
    canvasExport: export1,
    webglVendor,
    webglRenderer,
  };
}"""


class _ProbeServer:
    def __init__(self) -> None:
        self.headers_by_tag: dict[str, dict[str, str | None]] = {}
        headers_by_tag = self.headers_by_tag

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                tag = self.path.lstrip("/") or "root"
                headers_by_tag[tag] = {
                    "user_agent": self.headers.get("User-Agent"),
                    "accept_language": self.headers.get("Accept-Language"),
                }
                body = b"<!doctype html><html><head><title>probe</title></head><body><p>ok</p></body></html>"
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


async def _probe_page(page, server: _ProbeServer, tag: str, *, navigate: bool = True) -> dict[str, object]:
    if navigate:
        await page.goto(server.url(tag), wait_until="domcontentloaded")
    data = await page.evaluate(PROBE_JS)
    data["requestHeaders"] = server.headers_by_tag.get(tag)
    return data


@requires_chromium
class SessionPresentationChromiumTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.server = _ProbeServer()
        self.server.start()
        self.settings = _settings(Path(self.tmp.name))
        self.settings.allowed_hosts = "127.0.0.1,localhost"
        self.settings.max_sessions = 4
        self.settings.shadow_browse_enabled = True
        self.manager = BrowserManager(self.settings)
        self.manager.audit.append = AsyncMock()
        self.manager._persist_session = AsyncMock()
        self.manager._settle = AsyncMock()
        self.manager._maybe_provision_session_tunnel = AsyncMock()
        self.app = SimpleNamespace(
            state=SimpleNamespace(
                browser_manager=self.manager,
                network_inspectors={},
                cdp_sessions={},
                settings=self.settings,
            )
        )
        _register_session_hooks(self.app)
        self.assertIsNotNone(self.manager._session_created_hook)

    async def asyncTearDown(self) -> None:
        self.server.stop()
        self.tmp.cleanup()

    async def test_session_pages_match_bare_chromium_context(self) -> None:
        from playwright.async_api import async_playwright

        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(
                executable_path=chromium_executable(),
                headless=True,
                args=[STORAGE_PARTITIONING_ON],
            )
            launched_shadow_browsers: list = []

            async def _launch_headless(**kwargs):
                shadow_browser = await playwright.chromium.launch(
                    executable_path=chromium_executable(),
                    headless=True,
                    args=kwargs.get("args", []),
                )
                launched_shadow_browsers.append(shadow_browser)
                return shadow_browser

            self.manager.playwright = SimpleNamespace(chromium=SimpleNamespace(launch=_launch_headless))  # type: ignore[assignment]
            self.manager._acquire_session_browser = AsyncMock(return_value=(browser, None))  # type: ignore[method-assign]

            bare_context = None
            session_ids: list[str] = []
            try:
                bare_context = await browser.new_context(
                    viewport={
                        "width": self.settings.default_viewport_width,
                        "height": self.settings.default_viewport_height,
                    },
                    accept_downloads=True,
                )
                bare_page = await bare_context.new_page()
                baseline = await _probe_page(bare_page, self.server, "bare")
                self.assertTrue(baseline["canvasExportStable"], baseline)

                created = await self.manager.create_session(name="primary", start_url=self.server.url("first"))
                primary_id = created["id"]
                session_ids.append(primary_id)
                primary = self.manager.sessions[primary_id]
                first_probe = await _probe_page(primary.page, self.server, "first", navigate=False)

                tab = await primary.context.new_page()
                tab_probe = await _probe_page(tab, self.server, "tab")

                popup_url = self.server.url("popup")
                async with primary.context.expect_page() as popup_info:
                    await primary.page.evaluate("(url) => { window.open(url); }", popup_url)
                popup = await popup_info.value
                await popup.wait_for_load_state("domcontentloaded")
                popup_probe = await _probe_page(popup, self.server, "popup", navigate=False)

                forked = await self.manager.fork_session(primary_id)
                fork_id = forked["id"]
                session_ids.append(fork_id)
                fork_session = self.manager.sessions[fork_id]
                fork_probe = await _probe_page(fork_session.page, self.server, "fork")

                with regular_user():
                    shadow = await self.manager.enable_shadow_browse(primary_id)
                shadow_id = shadow["shadow_session_id"]
                session_ids.append(shadow_id)
                shadow_session = self.manager.sessions[shadow_id]
                shadow_probe = await _probe_page(shadow_session.page, self.server, "shadow")

                for label, observed in (
                    ("first page", first_probe),
                    ("new tab", tab_probe),
                    ("popup", popup_probe),
                    ("fork", fork_probe),
                    ("shadow", shadow_probe),
                ):
                    with self.subTest(surface=label):
                        self.assertEqual(observed, baseline)

                # Positive control: an explicit user_agent still applies to both JS and HTTP headers.
                explicit = await self.manager.create_session(
                    name="explicit-ua",
                    start_url=self.server.url("explicit"),
                    user_agent="Explicit/1.0",
                )
                explicit_id = explicit["id"]
                session_ids.append(explicit_id)
                explicit_session = self.manager.sessions[explicit_id]
                explicit_probe = await _probe_page(explicit_session.page, self.server, "explicit", navigate=False)
                self.assertEqual(explicit_probe["userAgent"], "Explicit/1.0")
                self.assertEqual(explicit_probe["requestHeaders"]["user_agent"], "Explicit/1.0")
            finally:
                for sid in reversed(session_ids):
                    session = self.manager.sessions.pop(sid, None)
                    if session is not None:
                        try:
                            await session.context.close()
                        except Exception:
                            pass
                if bare_context is not None:
                    await bare_context.close()
                for shadow_browser in launched_shadow_browsers:
                    await shadow_browser.close()
                await browser.close()


if __name__ == "__main__":
    unittest.main()
