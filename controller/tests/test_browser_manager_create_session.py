from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.browser_manager import BrowserManager
from app.config import Settings
from tests._fake_cdp import FakeCDPSession, new_context_id, page_session_for


def _settings(root: Path) -> Settings:
    return Settings(
        ARTIFACT_ROOT=str(root / "artifacts"),
        UPLOAD_ROOT=str(root / "uploads"),
        AUTH_ROOT=str(root / "auth"),
        APPROVAL_ROOT=str(root / "approvals"),
        AUDIT_ROOT=str(root / "audit"),
        WITNESS_ROOT=str(root / "witness"),
        SESSION_STORE_ROOT=str(root / "sessions"),
        REMOTE_ACCESS_INFO_PATH=str(root / "tunnels/reverse-ssh.json"),
        BROWSER_WS_ENDPOINT_FILE=str(root / "missing-ws.txt"),
        WITNESS_ENABLED=False,
        NETWORK_INSPECTOR_ENABLED=False,
        ENABLE_TRACING=False,
        STEALTH_ENABLED=False,
        MAX_SESSIONS=2,
    )


class FakePage:
    def __init__(self) -> None:
        self.url = "about:blank"
        self.on = unittest.mock.Mock()
        self.set_default_timeout = unittest.mock.Mock()
        self.goto = AsyncMock(side_effect=self._goto)
        self.title = AsyncMock(return_value="Fixture Page")

    async def _goto(self, url: str, wait_until: str = "domcontentloaded") -> None:
        self.url = url


class FakeContext:
    def __init__(self, page: FakePage) -> None:
        self.page = page
        self.pages = [page]
        self.on = unittest.mock.Mock()
        # Runs the "close" listeners, as Playwright does once a context has closed.
        self.close = AsyncMock(side_effect=self._closed)
        self.new_page = AsyncMock(return_value=page)
        self.set_default_timeout = unittest.mock.Mock()
        self.add_init_script = AsyncMock()
        # What the pre-request gate reads from the first page to own the context (app/browser/request_gate.py).
        self.context_id = new_context_id()
        self.new_cdp_session = AsyncMock(side_effect=lambda _page: page_session_for(self.context_id))

    async def _closed(self) -> None:
        for call in self.on.call_args_list:
            if call.args[0] == "close":
                call.args[1](self)


class FakeBrowser:
    def __init__(self, context: FakeContext) -> None:
        self.context = context
        self.new_context = AsyncMock(return_value=context)
        # The pre-request gate's browser-level session, one per attach.
        self.cdp_sessions: list[FakeCDPSession] = []
        self.log: list = []
        self.new_browser_cdp_session = AsyncMock(side_effect=self._new_browser_cdp_session)

    async def _new_browser_cdp_session(self) -> FakeCDPSession:
        session = FakeCDPSession(log=self.log)
        self.cdp_sessions.append(session)
        return session


class BrowserManagerCreateSessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.manager = BrowserManager(_settings(self.root))
        self.manager.audit.append = AsyncMock()
        self.manager._persist_session = AsyncMock()
        self.manager._settle = AsyncMock()
        self.manager._maybe_provision_session_tunnel = AsyncMock()

    async def asyncTearDown(self) -> None:
        self.tmp.cleanup()

    async def test_the_network_inspector_is_given_the_sessions_refused_page_check(self) -> None:
        """A service worker's request is withheld while any tab of the session is refused (round 4, A2 item 5)."""
        self.manager.settings.network_inspector_enabled = True
        page, other = FakePage(), FakePage()
        context = FakeContext(page)
        context.pages.append(other)
        self.manager._acquire_session_browser = AsyncMock(return_value=(FakeBrowser(context), None))  # type: ignore[method-assign]

        result = await self.manager.create_session(name="fixture")
        inspector = self.manager.sessions[result["id"]].network_inspector

        self.assertTrue(callable(inspector.session_refused))
        self.assertFalse(inspector.session_refused())
        self.manager.page_provenance.committed(other, "https://refused.example/", url_refused=True)
        self.assertTrue(inspector.session_refused())

    async def test_create_session_builds_context_loads_memory_and_runs_hook(self) -> None:
        page = FakePage()
        context = FakeContext(page)
        browser = FakeBrowser(context)
        self.manager._acquire_session_browser = AsyncMock(return_value=(browser, None))  # type: ignore[method-assign]
        self.manager.memory = SimpleNamespace(
            get=AsyncMock(return_value=SimpleNamespace(to_system_prompt=lambda: "remember this"))
        )

        async def failing_hook(session_id: str, created_page) -> None:
            raise RuntimeError("hook failed")

        self.manager.register_extension_hooks(session_created=failing_hook)
        self.manager.settings.allowed_proxy_hosts = "http://proxy.example.com:8080"

        result = await self.manager.create_session(
            name="fixture",
            start_url="https://example.com",
            memory_profile="checkout",
            request_proxy_server="http://proxy.example.com:8080",
            request_proxy_username="alice",
            request_proxy_password="secret",
            user_agent="AutoBrowserTest/1.0",
            protection_mode="confidential",
            totp_secret="JBSWY3DPEHPK3PXP",
        )

        session = self.manager.sessions[result["id"]]
        self.assertEqual(result["name"], "fixture")
        self.assertEqual(session.metadata["memory_profile"], "checkout")
        self.assertEqual(session.metadata["memory_context"], "remember this")
        self.assertEqual(page.url, "https://example.com")
        # The pre-request gate's "close" (it owns the context until then), popups, every page's console messages, and
        # the first navigation of a popup the context has not reported yet.
        self.assertEqual(
            [c.args[0] for c in context.on.call_args_list],
            ["close", "page", "console", "request", "requestfailed", "response"],
        )
        page.on.assert_called()
        browser.new_context.assert_awaited_once()
        context_kwargs = browser.new_context.await_args.kwargs
        self.assertEqual(context_kwargs["user_agent"], "AutoBrowserTest/1.0")
        self.assertEqual(context_kwargs["proxy"]["username"], "alice")
        self.manager._persist_session.assert_awaited()

    async def test_network_inspector_listens_to_every_tab(self) -> None:
        """Attached to the first page, the network log missed popups and new
        tabs, and recorded nothing once the first tab was closed."""
        self.manager.settings.network_inspector_enabled = True
        page = FakePage()
        context = FakeContext(page)
        self.manager._acquire_session_browser = AsyncMock(return_value=(FakeBrowser(context), None))  # type: ignore[method-assign]

        result = await self.manager.create_session(name="fixture")

        inspector = self.manager.sessions[result["id"]].network_inspector
        self.assertIs(inspector._page, context)
        context_events = {call.args[0] for call in context.on.call_args_list}
        self.assertTrue({"request", "response", "requestfailed", "requestfinished"} <= context_events)

    async def test_create_session_rejects_conflicting_auth_and_proxy_inputs(self) -> None:
        with self.assertRaises(ValueError):
            await self.manager.create_session(storage_state_path="state.json", auth_profile="ops")
        with self.assertRaises(ValueError):
            await self.manager.create_session(
                proxy_persona="east", request_proxy_server="http://proxy.example.com:8080"
            )

    async def test_session_limit_message_mentions_shared_browser_mode(self) -> None:
        self.manager.settings.max_sessions = 1
        self.manager.sessions["session-1"] = SimpleNamespace(owner=None)  # type: ignore[assignment]

        with self.assertRaisesRegex(RuntimeError, "one visible desktop"):
            self.manager._check_session_limit()

    async def test_failed_create_undoes_what_the_created_hook_registered(self) -> None:
        """create_session failing at page.goto, after the created hook ran, left the
        dead session's network inspector in app.state.network_inspectors for good:
        only the closed path removed it, and a failed create never gets there."""
        from app.startup.extensions import _register_session_hooks

        self.manager.settings.network_inspector_enabled = True
        app = SimpleNamespace(
            state=SimpleNamespace(
                browser_manager=self.manager,
                network_inspectors={},
                cdp_sessions={},
                settings=self.manager.settings,
                curator_adapter=None,
            )
        )
        _register_session_hooks(app)
        page = FakePage()
        page.goto = AsyncMock(side_effect=RuntimeError("net::ERR_CONNECTION_REFUSED"))
        self.manager._acquire_session_browser = AsyncMock(return_value=(FakeBrowser(FakeContext(page)), None))  # type: ignore[method-assign]

        with self.assertRaisesRegex(RuntimeError, "ERR_CONNECTION_REFUSED"):
            await self.manager.create_session(name="doomed", start_url="https://example.com")

        self.assertEqual(self.manager.sessions, {})
        self.assertEqual(app.state.network_inspectors, {})
        self.assertEqual(app.state.cdp_sessions, {})

    async def test_create_failed_hook_only_runs_after_the_created_hook_did(self) -> None:
        events: list[str] = []

        async def created(session_id: str, created_page) -> None:
            events.append("created")

        async def create_failed(session_id: str) -> None:
            events.append("create_failed")

        self.manager.register_extension_hooks(session_created=created, session_create_failed=create_failed)

        # Fails before the created hook: nothing to undo.
        self.manager._acquire_session_browser = AsyncMock(side_effect=RuntimeError("no browser"))  # type: ignore[method-assign]
        with self.assertRaisesRegex(RuntimeError, "no browser"):
            await self.manager.create_session(name="early")
        self.assertEqual(events, [])

        # Fails after it: undone, and a broken undo hook does not hide the real error.
        async def broken_create_failed(session_id: str) -> None:
            events.append("create_failed")
            raise RuntimeError("undo exploded")

        self.manager.register_extension_hooks(session_created=created, session_create_failed=broken_create_failed)
        page = FakePage()
        page.goto = AsyncMock(side_effect=RuntimeError("goto failed"))
        self.manager._acquire_session_browser = AsyncMock(return_value=(FakeBrowser(FakeContext(page)), None))  # type: ignore[method-assign]
        with self.assertRaisesRegex(RuntimeError, "goto failed"):
            await self.manager.create_session(name="late", start_url="https://example.com")
        self.assertEqual(events, ["created", "create_failed"])


if __name__ == "__main__":
    unittest.main()
