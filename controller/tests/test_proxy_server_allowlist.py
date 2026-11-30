"""Red-first regression tests for explicit proxy_server allowlisting, credential isolation, and MCP stripping (3-5)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.browser_manager import BrowserManager
from app.config import Settings
from app.models import McpToolCallRequest
from app.routes.sessions import create_sessions_router
from app.tool_gateway import McpToolGateway


class FakePage:
    def __init__(self) -> None:
        self.url = "about:blank"
        self.on = MagicMock()

    async def goto(self, url: str, **_: object) -> None:
        self.url = url

    async def title(self) -> str:
        return "Fixture"


class FakeContext:
    def __init__(self, page: FakePage) -> None:
        self._page = page
        self.pages = [page]
        self.tracing = SimpleNamespace(start=AsyncMock(), stop=AsyncMock())
        self.set_default_timeout = MagicMock()
        self.on = MagicMock()

    async def new_page(self) -> FakePage:
        return self._page

    async def close(self) -> None:
        return None


class FakeBrowser:
    def __init__(self, context: FakeContext) -> None:
        self._context = context
        self.new_context = AsyncMock(return_value=context)


def _make_manager(tmp: str, **overrides: object) -> tuple[BrowserManager, FakeBrowser]:
    overrides.setdefault("max_sessions", 10)
    settings = Settings(
        _env_file=None,
        artifact_root=str(Path(tmp) / "artifacts"),
        auth_root=str(Path(tmp) / "auth"),
        upload_root=str(Path(tmp) / "uploads"),
        enable_tracing=False,
        stealth_enabled=False,
        network_inspector_enabled=False,
        **overrides,
    )
    manager = BrowserManager(settings)
    page = FakePage()
    context = FakeContext(page)
    browser = FakeBrowser(context)
    manager._acquire_session_browser = AsyncMock(return_value=(browser, None))  # type: ignore[method-assign]
    manager.request_gates = SimpleNamespace(require=AsyncMock(return_value=None))  # type: ignore[assignment]
    manager.window_births = SimpleNamespace(watch=AsyncMock())  # type: ignore[assignment]
    manager._persist_session = AsyncMock()  # type: ignore[method-assign]
    manager._maybe_provision_session_tunnel = AsyncMock()  # type: ignore[method-assign]
    manager.witness_bridge.record_session_receipt = AsyncMock()  # type: ignore[method-assign]
    manager.audit = SimpleNamespace(append=AsyncMock())  # type: ignore[assignment]
    return manager, browser


class ProxyServerAllowlistTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    async def test_explicit_proxy_server_denied_by_default(self) -> None:
        manager, browser = _make_manager(self._tmp.name)

        with self.assertRaises(PermissionError):
            await manager.create_session(request_proxy_server="http://169.254.169.254:80")

        browser.new_context.assert_not_awaited()

    async def test_allowlisted_scheme_host_port_enforced_strictly(self) -> None:
        manager, browser = _make_manager(
            self._tmp.name,
            allowed_proxy_hosts="http://proxy.example.com:8080,socks5://[::1]:1080,http://plain.example.com",
        )

        # Allowed exact scheme+host+port
        await manager.create_session(request_proxy_server="http://proxy.example.com:8080")
        self.assertEqual(browser.new_context.await_args.kwargs["proxy"], {"server": "http://proxy.example.com:8080"})

        # Allowed IPv6
        await manager.create_session(request_proxy_server="socks5://[::1]:1080")
        self.assertEqual(browser.new_context.await_args.kwargs["proxy"], {"server": "socks5://[::1]:1080"})

        # Allowed default-port normalization (http -> 80)
        await manager.create_session(request_proxy_server="http://plain.example.com:80")
        self.assertEqual(browser.new_context.await_args.kwargs["proxy"], {"server": "http://plain.example.com:80"})

        # Wrong scheme, wrong port, subdomain spoofing, different host all rejected
        for blocked in (
            "https://proxy.example.com:8080",
            "http://proxy.example.com:9090",
            "http://evil.proxy.example.com:8080",
            "http://proxy.example.com.evil.com:8080",
            "http://plain.example.com:8080",
            "http://169.254.169.254:80",
        ):
            with self.subTest(blocked=blocked):
                with self.assertRaises(PermissionError):
                    await manager.create_session(request_proxy_server=blocked)

    async def test_host_port_allowlist_entry_matches_any_proxy_scheme_on_exact_port(self) -> None:
        manager, _ = _make_manager(self._tmp.name, allowed_proxy_hosts="proxy.internal:8080")

        await manager.create_session(request_proxy_server="http://proxy.internal:8080")
        await manager.create_session(request_proxy_server="socks5://proxy.internal:8080")

        with self.assertRaises(PermissionError):
            await manager.create_session(request_proxy_server="http://proxy.internal:8081")

    async def test_explicit_proxy_never_inherits_default_proxy_credentials(self) -> None:
        """Credential crossover fix: explicit request_proxy_server must never receive default_proxy credentials."""
        manager, browser = _make_manager(
            self._tmp.name,
            default_proxy_server="http://corp.proxy.internal:3128",
            default_proxy_username="corp-user",
            default_proxy_password="corp-secret-password",
            allowed_proxy_hosts="http://alt.proxy.internal:8080",
        )

        # Explicit proxy without credentials -> NO corp credentials sent!
        await manager.create_session(request_proxy_server="http://alt.proxy.internal:8080")
        proxy_cfg = browser.new_context.await_args.kwargs["proxy"]
        self.assertEqual(proxy_cfg, {"server": "http://alt.proxy.internal:8080"})
        self.assertNotIn("username", proxy_cfg)
        self.assertNotIn("password", proxy_cfg)

        # Default session without explicit proxy -> STILL uses corp default + credentials
        await manager.create_session()
        default_cfg = browser.new_context.await_args.kwargs["proxy"]
        self.assertEqual(
            default_cfg,
            {
                "server": "http://corp.proxy.internal:3128",
                "username": "corp-user",
                "password": "corp-secret-password",
            },
        )

    async def test_proxy_persona_allowed_even_when_allowlist_empty(self) -> None:
        manager, browser = _make_manager(self._tmp.name)
        manager.proxy_store = SimpleNamespace(
            resolve_proxy=MagicMock(
                return_value={"server": "http://persona.proxy:3128", "username": "puser", "password": "ppw"}
            )
        )  # type: ignore[assignment]

        await manager.create_session(proxy_persona="east")
        self.assertEqual(
            browser.new_context.await_args.kwargs["proxy"],
            {"server": "http://persona.proxy:3128", "username": "puser", "password": "ppw"},
        )

    async def test_audit_and_witness_record_proxy_target_without_credentials(self) -> None:
        manager, browser = _make_manager(self._tmp.name, allowed_proxy_hosts="http://proxy.example.com:8080")

        # Embedded credentials inside proxy_server must be rejected up front (use proxy_username/proxy_password)
        with self.assertRaises(ValueError):
            await manager.create_session(
                request_proxy_server="http://embedded-user:embedded-pass@proxy.example.com:8080",
            )

        await manager.create_session(
            request_proxy_server="http://PROXY.EXAMPLE.COM.:8080/",
            request_proxy_username="alice",
            request_proxy_password="top-secret-password",
        )

        # Playwright receives canonicalized URL (no trailing dot / trailing slash / uppercase drift)
        self.assertEqual(
            browser.new_context.await_args.kwargs["proxy"],
            {
                "server": "http://proxy.example.com:8080",
                "username": "alice",
                "password": "top-secret-password",
            },
        )
        witness_meta = manager.witness_bridge.record_session_receipt.await_args.kwargs["metadata"]
        audit_details = manager.audit.append.await_args.kwargs["details"]
        self.assertEqual(witness_meta["proxy_target"], "http://proxy.example.com:8080")
        self.assertEqual(audit_details["proxy_target"], "http://proxy.example.com:8080")
        for blob in (str(witness_meta), str(audit_details)):
            self.assertNotIn("top-secret-password", blob)

    async def test_parser_disagreement_port_zero_socks5h_and_malformed_allowlist(self) -> None:
        manager, browser = _make_manager(
            self._tmp.name,
            allowed_proxy_hosts=(
                "*,http://u:secret-typo@bad,proxy.bad:0,proxy.bad:70000,proxy.bad:²³,socks5://proxy.example.com:1080"
            ),
        )

        # Valid entry after malformed entries still matches; warning logs entry index only, NEVER raw entry text
        with self.assertLogs("app.browser.services.session_creation", level="WARNING") as logs:
            await manager.create_session(request_proxy_server="socks5://proxy.example.com:1080")
        joined_logs = "\n".join(logs.output)
        self.assertIn("ALLOWED_PROXY_HOSTS entry #1", joined_logs)
        self.assertNotIn("secret-typo", joined_logs)
        self.assertEqual(browser.new_context.await_args.kwargs["proxy"], {"server": "socks5://proxy.example.com:1080"})

        # Whitespace inside authority, port 0, path/query, backslash tricks, and unsupported socks5h all refused
        for bad_url in (
            "http://proxy.example.com :8080",
            "http://proxy.example.com:0",
            "http://proxy.example.com:8080/path",
            "http://169.254.169.254\\@proxy.example.com:8080",
            "socks5h://proxy.example.com:1080",
        ):
            with self.subTest(bad_url=bad_url):
                with self.assertRaises(ValueError):
                    await manager.create_session(request_proxy_server=bad_url)

        # IPv4-mapped IPv6 matches canonical IPv4 and is denied when not allowlisted
        with self.assertRaises(PermissionError):
            await manager.create_session(request_proxy_server="http://[::ffff:169.254.169.254]:80")

        # Dangling proxy credentials without proxy_server raise ValueError
        with self.assertRaises(ValueError):
            await manager.create_session(request_proxy_username="alice")

    async def test_proxy_allowlist_checked_before_session_limit(self) -> None:
        manager, _ = _make_manager(self._tmp.name, max_sessions=1)
        await manager.create_session()
        with self.assertRaises(PermissionError):
            await manager.create_session(request_proxy_server="http://169.254.169.254:80")

    def test_proxy_persona_summary_strips_embedded_credentials(self) -> None:
        from app.proxy_personas import ProxyPersonaStore

        summary = ProxyPersonaStore._summary(
            "legacy",
            {"server": "http://legacy-user:legacy-pass@proxy.example.com:8080", "username": None, "password": None},
        )
        self.assertEqual(summary["server"], "http://proxy.example.com:8080")
        self.assertTrue(summary["has_password"])
        self.assertNotIn("legacy-pass", str(summary))

        # Malformed port with embedded credentials must fail closed, never returning raw userinfo
        bad = ProxyPersonaStore._summary(
            "broken",
            {"server": "http://legacy-user:legacy-pass@proxy.example.com:badport", "username": None, "password": None},
        )
        self.assertEqual(bad["server"], "[invalid proxy server]")
        self.assertTrue(bad["has_password"])
        self.assertNotIn("legacy-pass", str(bad))

    async def test_mcp_create_session_rejects_raw_proxy_server(self) -> None:
        manager = SimpleNamespace(create_session=AsyncMock(return_value={"id": "s-1"}))
        gateway = McpToolGateway(manager=manager, orchestrator=None, job_queue=None)

        # Schema itself must not advertise raw proxy_server/proxy_username/proxy_password
        tools = {tool["name"]: tool for tool in gateway.list_tools()}
        props = tools["browser.create_session"]["inputSchema"]["properties"]
        self.assertNotIn("proxy_server", props)
        self.assertNotIn("proxy_username", props)
        self.assertNotIn("proxy_password", props)
        self.assertIn("proxy_persona", props)

        # Calling with proxy_server must return an error and never reach manager.create_session
        response = await gateway.call_tool(
            McpToolCallRequest(
                name="browser.create_session",
                arguments={"name": "s", "proxy_server": "http://169.254.169.254:80"},
            )
        )
        self.assertTrue(response.isError)
        manager.create_session.assert_not_awaited()

    def test_rest_post_sessions_refuses_unallowlisted_proxy_with_403(self) -> None:
        manager, _ = _make_manager(self._tmp.name)
        app = FastAPI()
        app.include_router(create_sessions_router(manager=manager))
        client = TestClient(app, base_url="http://127.0.0.1")
        response = client.post("/sessions", json={"proxy_server": "http://169.254.169.254:80"})
        self.assertEqual(response.status_code, 403)
