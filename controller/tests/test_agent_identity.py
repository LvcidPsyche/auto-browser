"""Unit tests for AGENT_IDENTITY validation, pacing interaction, and User-Agent enforcement."""

from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError

from app.browser.services.actions import BrowserActionService
from app.browser_manager import BrowserManager
from app.config import Settings
from tests.test_browser_manager_create_session import FakeBrowser, FakeContext, FakePage, _settings


class _CdpFakeBrowser(FakeBrowser):
    def __init__(self, context: FakeContext, base_ua: str = "Mozilla/5.0 Chrome/159.0.0.0") -> None:
        super().__init__(context)
        self.base_ua = base_ua
        self.version_calls = 0
        orig_new_cdp = self.new_browser_cdp_session

        async def _wrapped_new_cdp():
            cdp = await orig_new_cdp()
            orig_send = cdp.send

            async def _send(method: str, params=None):
                if method == "Browser.getVersion":
                    self.version_calls += 1
                    return {"userAgent": self.base_ua}
                return await orig_send(method, params) if params is not None else await orig_send(method)

            cdp.send = _send
            return cdp

        self.new_browser_cdp_session = AsyncMock(side_effect=_wrapped_new_cdp)


class AgentIdentitySettingsTests(unittest.TestCase):
    def test_valid_and_empty_agent_identity(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGENT_IDENTITY", None)
            os.environ.pop("HUMAN_LIKE_INPUT", None)
            self.assertIsNone(Settings(_env_file=None).agent_identity)
        for empty in ("", "   "):
            with self.subTest(empty=empty), patch.dict(os.environ, {"AGENT_IDENTITY": empty}, clear=False):
                os.environ.pop("HUMAN_LIKE_INPUT", None)
                self.assertIsNone(Settings(_env_file=None).agent_identity)

        for valid in ("A", "ops-agent", "ops.agent_2-v1", "x" * 64):
            with self.subTest(valid=valid), patch.dict(os.environ, {"AGENT_IDENTITY": valid}, clear=False):
                os.environ.pop("HUMAN_LIKE_INPUT", None)
                s = Settings(_env_file=None)
                self.assertEqual(s.agent_identity, valid)
                self.assertFalse(s.human_like_input)

    def test_invalid_agent_identity_refuses_startup(self) -> None:
        for bad in ("x" * 65, "has space", "slash/name", "semi;colon", "line\nbreak", "at@sign", "parens(1)"):
            with self.subTest(bad=bad), patch.dict(os.environ, {"AGENT_IDENTITY": bad}, clear=False):
                with self.assertRaises(ValidationError):
                    Settings(_env_file=None)

    def test_agent_identity_forces_human_like_input_off_and_refuses_explicit_true(self) -> None:
        with patch.dict(os.environ, {"AGENT_IDENTITY": "ops-agent"}, clear=False):
            os.environ.pop("HUMAN_LIKE_INPUT", None)
            s = Settings(_env_file=None)
            self.assertFalse(s.human_like_input)
            svc = BrowserActionService(SimpleNamespace(settings=s))
            self.assertFalse(svc.human_like_input)

        with patch.dict(os.environ, {"AGENT_IDENTITY": "ops-agent", "HUMAN_LIKE_INPUT": "false"}, clear=False):
            s = Settings(_env_file=None)
            self.assertFalse(s.human_like_input)

        with patch.dict(os.environ, {"AGENT_IDENTITY": "ops-agent", "HUMAN_LIKE_INPUT": "true"}, clear=False):
            with self.assertRaises(ValidationError) as raised:
                Settings(_env_file=None)
            self.assertIn("HUMAN_LIKE_INPUT", str(raised.exception))
            self.assertIn("AGENT_IDENTITY", str(raised.exception))

        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("AGENT_IDENTITY=ops-agent\nHUMAN_LIKE_INPUT=true\n", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("AGENT_IDENTITY", None)
                os.environ.pop("HUMAN_LIKE_INPUT", None)
                with self.assertRaises(ValidationError):
                    Settings(_env_file=env_file)


class AgentIdentitySessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = _settings(Path(self.tmp.name))
        self.settings.agent_identity = "ops-agent"
        self.settings.human_like_input = False
        self.settings.max_sessions = 4
        self.manager = BrowserManager(self.settings)
        self.manager.audit.append = AsyncMock()
        self.manager._persist_session = AsyncMock()
        self.manager._settle = AsyncMock()
        self.manager._maybe_provision_session_tunnel = AsyncMock()

    async def asyncTearDown(self) -> None:
        self.tmp.cleanup()

    async def test_browser_ua_cached_once_per_browser_and_appends_token(self) -> None:
        ctx = FakeContext(FakePage())
        browser = _CdpFakeBrowser(ctx, base_ua="Mozilla/5.0 TestChrome/159.0")
        self.manager._acquire_session_browser = AsyncMock(return_value=(browser, None))  # type: ignore[method-assign]

        s1 = (await self.manager.create_session(name="one"))["id"]
        s2 = (await self.manager.create_session(name="two"))["id"]

        expected = "Mozilla/5.0 TestChrome/159.0 Agent/ops-agent"
        self.assertEqual(self.manager.sessions[s1].user_agent, expected)
        self.assertEqual(self.manager.sessions[s2].user_agent, expected)
        self.assertEqual(browser.version_calls, 1)
        self.assertEqual(
            [call.kwargs.get("user_agent") for call in browser.new_context.await_args_list],
            [expected, expected],
        )

    async def test_concurrent_first_sessions_query_browser_version_once(self) -> None:
        ctx = FakeContext(FakePage())
        browser = _CdpFakeBrowser(ctx, base_ua="Mozilla/5.0 TestChrome/159.0")
        started = asyncio.Event()
        release = asyncio.Event()
        orig_new_cdp = browser.new_browser_cdp_session

        async def _slow_cdp():
            started.set()
            await release.wait()
            return await orig_new_cdp()

        browser.new_browser_cdp_session = AsyncMock(side_effect=_slow_cdp)
        self.manager._acquire_session_browser = AsyncMock(return_value=(browser, None))  # type: ignore[method-assign]

        t1 = asyncio.create_task(self.manager.create_session(name="one"))
        await started.wait()
        t2 = asyncio.create_task(self.manager.create_session(name="two"))
        await asyncio.sleep(0)
        release.set()
        r1, r2 = await asyncio.gather(t1, t2)

        expected = "Mozilla/5.0 TestChrome/159.0 Agent/ops-agent"
        self.assertEqual(self.manager.sessions[r1["id"]].user_agent, expected)
        self.assertEqual(self.manager.sessions[r2["id"]].user_agent, expected)
        self.assertEqual(browser.version_calls, 1)

    async def test_explicit_user_agent_without_exact_token_is_refused(self) -> None:
        ctx = FakeContext(FakePage())
        browser = _CdpFakeBrowser(ctx)
        self.manager._acquire_session_browser = AsyncMock(return_value=(browser, None))  # type: ignore[method-assign]

        for bad_ua in ("", "Custom/1.0", "Custom/1.0 Agent/ops-agent-extra", "Custom/1.0 XAgent/ops-agent"):
            with self.subTest(user_agent=bad_ua), self.assertRaises(ValueError):
                await self.manager.create_session(name="bad", user_agent=bad_ua)

        # Valid explicit UA containing exact token succeeds.
        ok_id = (await self.manager.create_session(name="ok", user_agent="Custom/1.0 Agent/ops-agent"))["id"]
        self.assertEqual(self.manager.sessions[ok_id].user_agent, "Custom/1.0 Agent/ops-agent")

        # Fork with an explicit UA lacking the token (including empty string) is also refused.
        source = self.manager.sessions[ok_id]
        source.context.storage_state = AsyncMock(return_value={"cookies": [], "origins": []})
        for bad_fork_ua in ("", "ForkWithoutToken/1.0"):
            with self.subTest(fork_user_agent=bad_fork_ua), self.assertRaises(ValueError):
                await self.manager.fork_session(ok_id, user_agent=bad_fork_ua)


if __name__ == "__main__":
    unittest.main()
