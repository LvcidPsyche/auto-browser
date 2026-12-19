"""The session's ACTION_TIMEOUT_MS applies to the first page, new tabs, and popups."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from app.browser_manager import BrowserManager
from tests._chromium import chromium_executable, requires_chromium
from tests.test_browser_manager_create_session import _settings

BLANK = "data:text/html,<p>x</p>"
# A locator wait on an element that never appears fails after the default timeout.
SESSION_TIMEOUT_MS = 700


async def _launch(playwright):
    return await playwright.chromium.launch(executable_path=chromium_executable(), headless=True)


async def _timeout_error(page) -> str | None:
    """How long this page waits for a missing element."""
    try:
        await page.locator("#never-there").wait_for()
        return None
    except Exception as exc:  # the Playwright timeout names the limit it applied
        return str(exc).splitlines()[0]


@requires_chromium
class SessionPagesShareDefaultTimeoutTests(unittest.IsolatedAsyncioTestCase):
    """The default timeout is set on the context before the first page exists so
    tabs opened later and popups inherit ACTION_TIMEOUT_MS instead of Playwright's 30 s default."""

    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        settings = _settings(Path(self.tmp.name))
        settings.action_timeout_ms = SESSION_TIMEOUT_MS
        self.manager = BrowserManager(settings)
        self.manager.audit.append = AsyncMock()
        self.manager._persist_session = AsyncMock()
        self.manager._settle = AsyncMock()
        self.manager._maybe_provision_session_tunnel = AsyncMock()

    async def asyncTearDown(self) -> None:
        self.tmp.cleanup()

    async def test_first_page_new_tab_and_popup_all_inherit_default_timeout(self) -> None:
        from playwright.async_api import async_playwright

        async with async_playwright() as playwright:
            browser = await _launch(playwright)
            try:
                self.manager._acquire_session_browser = AsyncMock(return_value=(browser, None))  # type: ignore[method-assign]
                session = self.manager.sessions[(await self.manager.create_session(name="tabs"))["id"]]
                try:
                    first = session.page
                    await first.goto(BLANK)
                    tab = await session.context.new_page()
                    await tab.goto(BLANK)
                    async with session.context.expect_page() as popup_info:
                        await first.evaluate("() => { window.open('about:blank'); }")
                    popup = await popup_info.value
                    results = {
                        "first page": await _timeout_error(first),
                        "new tab": await _timeout_error(tab),
                        "popup": await _timeout_error(popup),
                    }
                finally:
                    await session.context.close()
            finally:
                await browser.close()

        for name, timeout_line in results.items():
            with self.subTest(page=name):
                self.assertIn(f"Timeout {SESSION_TIMEOUT_MS}ms", timeout_line or "", timeout_line)


if __name__ == "__main__":
    unittest.main()
