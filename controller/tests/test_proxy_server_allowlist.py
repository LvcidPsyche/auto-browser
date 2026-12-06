"""Red-first regression tests for explicit proxy_server allowlisting, credential isolation, and MCP stripping (3-5)."""

from __future__ import annotations

import json
import logging
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.app_factory import ControllerServices, build_controller_services
from app.browser_manager import BrowserManager
from app.config import Settings
from app.models import McpToolCallRequest, McpToolCallResponse
from app.proxy_personas import ProxyPersonaStore
from app.routes.operations import create_operations_router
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


def _test_settings(tmp: str, **overrides: object) -> Settings:
    overrides.setdefault("max_sessions", 10)
    return Settings(
        _env_file=None,
        artifact_root=str(Path(tmp) / "artifacts"),
        auth_root=str(Path(tmp) / "auth"),
        upload_root=str(Path(tmp) / "uploads"),
        enable_tracing=False,
        stealth_enabled=False,
        network_inspector_enabled=False,
        **overrides,
    )


def _make_manager(tmp: str, **overrides: object) -> tuple[BrowserManager, FakeBrowser]:
    manager = BrowserManager(_test_settings(tmp, **overrides))
    return manager, _stub_browser(manager)


def _make_services(tmp: str, **overrides: object) -> tuple[ControllerServices, FakeBrowser]:
    """The controller's services wired as app_factory wires them, with a persona file of their own and every MCP tool."""
    overrides.setdefault("proxy_persona_file", str(Path(tmp) / "personas.json"))
    overrides.setdefault("mcp_tool_profile", "full")
    services = build_controller_services(_test_settings(tmp, **overrides), version="test")
    return services, _stub_browser(services.manager)


def _stub_browser(manager: BrowserManager) -> FakeBrowser:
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
    return browser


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


ALLOWED_PROXY = "http://proxy.example.com:8080"
METADATA_PROXY = "http://169.254.169.254:80"
OTHER_PROXY = "http://other.example.com:3128"
# What a hand-edited marked entry holds, none of which a refusal of it may show or log.
LEAK_WORDS = ("leakuser", "leakpass", "leakhost", "ｌｅａｋｈｏｓｔ")


@contextmanager
def _every_log_line() -> Iterator[list[str]]:
    """Every record any logger writes meanwhile, formatted with its traceback, as a handler on the root would."""
    lines: list[str] = []

    class _Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            lines.append(self.format(record))

    handler = _Collect(level=logging.DEBUG)
    handler.setFormatter(logging.Formatter("%(name)s %(levelname)s %(message)s"))
    root = logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        yield lines
    finally:
        root.removeHandler(handler)
        root.setLevel(level)


class RuntimePersonaAllowlistTests(unittest.IsolatedAsyncioTestCase):
    """A persona created through MCP or REST is held to ALLOWED_PROXY_HOSTS, as an explicit proxy_server is; one the
    operator wrote in PROXY_PERSONA_FILE is not. Before, a full-profile agent saved a persona for any server and
    opened a session through it."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.personas = Path(self._tmp.name) / "personas.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _stored(self) -> dict:
        return json.loads(self.personas.read_text(encoding="utf-8")) if self.personas.exists() else {}

    @staticmethod
    async def _tool(services: ControllerServices, name: str, arguments: dict) -> McpToolCallResponse:
        return await services.tool_gateway.call_tool(McpToolCallRequest(name=name, arguments=arguments))

    @staticmethod
    def _rest(services: ControllerServices) -> TestClient:
        app = FastAPI()
        app.include_router(
            create_operations_router(
                manager=services.manager, proxy_store=services.proxy_store, cron_service=services.cron_service
            )
        )
        app.include_router(create_sessions_router(manager=services.manager))
        return TestClient(app, base_url="http://127.0.0.1")

    async def test_mcp_persona_outside_allowlist_is_refused_and_no_session_reaches_it(self) -> None:
        services, browser = _make_services(self._tmp.name, allowed_proxy_hosts=ALLOWED_PROXY)

        created = await self._tool(services, "browser.create_proxy_persona", {"name": "p", "server": METADATA_PROXY})
        session = await self._tool(services, "browser.create_session", {"proxy_persona": "p"})

        self.assertTrue(created.isError, created.content)
        self.assertEqual(created.structuredContent["code"], "not_permitted")
        self.assertIn("ALLOWED_PROXY_HOSTS", created.structuredContent["error"])
        self.assertEqual(self._stored(), {})
        self.assertTrue(session.isError, session.content)
        browser.new_context.assert_not_awaited()

    async def test_mcp_persona_inside_allowlist_is_saved_and_its_session_uses_it(self) -> None:
        services, browser = _make_services(self._tmp.name, allowed_proxy_hosts=ALLOWED_PROXY)

        created = await self._tool(
            services,
            "browser.create_proxy_persona",
            {"name": "p", "server": ALLOWED_PROXY, "username": "pu", "password": "pp"},
        )
        session = await self._tool(services, "browser.create_session", {"proxy_persona": "p"})

        self.assertFalse(created.isError, created.content)
        self.assertFalse(session.isError, session.content)
        self.assertEqual(
            browser.new_context.await_args.kwargs["proxy"],
            {"server": ALLOWED_PROXY, "username": "pu", "password": "pp"},
        )

    async def test_runtime_persona_is_saved_in_the_canonical_form_the_check_passed(self) -> None:
        services, _ = _make_services(self._tmp.name, allowed_proxy_hosts=ALLOWED_PROXY)

        created = await self._tool(
            services, "browser.create_proxy_persona", {"name": "p", "server": "http://PROXY.EXAMPLE.COM.:8080/"}
        )

        self.assertFalse(created.isError, created.content)
        self.assertEqual(self._stored()["p"]["server"], ALLOWED_PROXY)

    async def test_runtime_persona_refused_in_every_form_the_check_refuses(self) -> None:
        # A host:port entry matches any proxy scheme on that port; socks5h is still refused (Chromium routes it direct).
        services, _ = _make_services(self._tmp.name, allowed_proxy_hosts="proxy.example.com:8080")

        for server in ("socks5h://proxy.example.com:8080", "http://[::ffff:169.254.169.254]:80"):
            with self.subTest(server=server):
                created = await self._tool(services, "browser.create_proxy_persona", {"name": "p", "server": server})
                self.assertTrue(created.isError, created.content)
        self.assertEqual(self._stored(), {})

    async def test_mcp_cannot_repoint_a_file_persona_outside_allowlist(self) -> None:
        self.personas.write_text(json.dumps({"east": {"server": "http://10.0.0.5:3128"}}), encoding="utf-8")
        before = self.personas.read_bytes()
        services, _ = _make_services(self._tmp.name, allowed_proxy_hosts=ALLOWED_PROXY)

        created = await self._tool(services, "browser.create_proxy_persona", {"name": "east", "server": METADATA_PROXY})

        self.assertTrue(created.isError, created.content)
        self.assertEqual(self.personas.read_bytes(), before)

    def test_rest_persona_outside_allowlist_is_refused_with_403(self) -> None:
        services, _ = _make_services(self._tmp.name, allowed_proxy_hosts=ALLOWED_PROXY)

        response = self._rest(services).post("/proxy-personas", json={"name": "p", "server": METADATA_PROXY})

        self.assertEqual(response.status_code, 403, response.text)
        self.assertIn("ALLOWED_PROXY_HOSTS", response.json()["detail"])
        self.assertEqual(self._stored(), {})

    def test_rest_persona_inside_allowlist_is_saved_and_its_session_uses_it(self) -> None:
        services, browser = _make_services(self._tmp.name, allowed_proxy_hosts=ALLOWED_PROXY)
        client = self._rest(services)

        created = client.post("/proxy-personas", json={"name": "p", "server": ALLOWED_PROXY})
        session = client.post("/sessions", json={"proxy_persona": "p"})

        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(session.status_code, 200, session.text)
        self.assertEqual(browser.new_context.await_args.kwargs["proxy"], {"server": ALLOWED_PROXY})

    async def test_default_empty_allowlist_refuses_every_runtime_persona(self) -> None:
        services, _ = _make_services(self._tmp.name)
        client = self._rest(services)

        for server in (ALLOWED_PROXY, "socks5://proxy.example.com:1080", METADATA_PROXY):
            with self.subTest(server=server):
                created = await self._tool(services, "browser.create_proxy_persona", {"name": "p", "server": server})
                self.assertTrue(created.isError, created.content)
                self.assertEqual(client.post("/proxy-personas", json={"name": "p", "server": server}).status_code, 403)
        self.assertEqual(self._stored(), {})

    async def test_file_persona_outside_allowlist_keeps_working(self) -> None:
        persona = {"server": "http://10.0.0.5:3128", "username": "fu", "password": "fp"}
        self.personas.write_text(json.dumps({"east": persona}), encoding="utf-8")

        for allowed in ("", OTHER_PROXY):  # ALLOWED_PROXY_HOSTS empty, then listing another proxy
            with self.subTest(allowed=allowed):
                services, browser = _make_services(self._tmp.name, allowed_proxy_hosts=allowed)
                session = await self._tool(services, "browser.create_session", {"proxy_persona": "east"})
                self.assertFalse(session.isError, session.content)
                self.assertEqual(browser.new_context.await_args.kwargs["proxy"], persona)

                services, browser = _make_services(self._tmp.name, allowed_proxy_hosts=allowed)
                session = self._rest(services).post("/sessions", json={"proxy_persona": "east"})
                self.assertEqual(session.status_code, 200, session.text)
                self.assertEqual(browser.new_context.await_args.kwargs["proxy"], persona)

    async def test_mcp_session_refused_once_the_persona_host_is_taken_off_the_list(self) -> None:
        services, _ = _make_services(self._tmp.name, allowed_proxy_hosts=ALLOWED_PROXY)
        created = await self._tool(services, "browser.create_proxy_persona", {"name": "p", "server": ALLOWED_PROXY})
        self.assertFalse(created.isError, created.content)
        # The controller restarted with the persona's host taken off ALLOWED_PROXY_HOSTS.
        restarted, browser = _make_services(self._tmp.name, allowed_proxy_hosts=OTHER_PROXY)

        session = await self._tool(restarted, "browser.create_session", {"proxy_persona": "p"})

        self.assertTrue(session.isError, session.content)
        self.assertEqual(session.structuredContent["code"], "not_permitted")
        self.assertIn("ALLOWED_PROXY_HOSTS", session.structuredContent["error"])
        browser.new_context.assert_not_awaited()

    def test_rest_session_refused_once_the_persona_host_is_taken_off_the_list(self) -> None:
        services, _ = _make_services(self._tmp.name, allowed_proxy_hosts=ALLOWED_PROXY)
        created = self._rest(services).post("/proxy-personas", json={"name": "p", "server": ALLOWED_PROXY})
        self.assertEqual(created.status_code, 200, created.text)
        # The controller restarted with the persona's host taken off ALLOWED_PROXY_HOSTS.
        restarted, browser = _make_services(self._tmp.name, allowed_proxy_hosts=OTHER_PROXY)

        session = self._rest(restarted).post("/sessions", json={"proxy_persona": "p"})

        self.assertEqual(session.status_code, 403, session.text)
        browser.new_context.assert_not_awaited()

    async def test_api_update_of_a_hand_written_persona_marks_it_and_holds_it_to_the_list(self) -> None:
        self.personas.write_text(json.dumps({"east": {"server": ALLOWED_PROXY, "password": "old"}}), encoding="utf-8")
        services, _ = _make_services(self._tmp.name, allowed_proxy_hosts=ALLOWED_PROXY)

        updated = await self._tool(
            services, "browser.create_proxy_persona", {"name": "east", "server": ALLOWED_PROXY, "password": "rotated"}
        )

        self.assertFalse(updated.isError, updated.content)
        self.assertEqual(self._stored()["east"]["saved_through"], "api")
        restarted, browser = _make_services(self._tmp.name, allowed_proxy_hosts=OTHER_PROXY)
        session = await self._tool(restarted, "browser.create_session", {"proxy_persona": "east"})
        self.assertTrue(session.isError, session.content)
        browser.new_context.assert_not_awaited()

    def test_summary_leaves_an_entry_that_already_starts_with_two_slashes_readable(self) -> None:
        summary = ProxyPersonaStore._summary(
            "slashes", {"server": "//legacy-user:legacy-pass@proxy.example.com:8080", "password": None}
        )

        self.assertEqual(summary["server"], "//proxy.example.com:8080")
        self.assertTrue(summary["has_password"])
        self.assertNotIn("legacy-pass", str(summary))

    def test_summary_has_password_only_when_credentials_were_found(self) -> None:
        for server in ("http://proxy.example.com:8080/path@x", "http://proxy.example.com:8080/?to=a@b"):
            with self.subTest(server=server):
                summary = ProxyPersonaStore._summary("at", {"server": server, "password": None})
                self.assertFalse(summary["has_password"])
                # Withheld all the same: an "@" outside what urlsplit took as credentials is not shown.
                self.assertEqual(summary["server"], "[invalid proxy server]")

    def test_summary_has_no_password_for_an_empty_embedded_one(self) -> None:
        for server, shown in (
            ("legacy-user:@proxy.example.com:8080", "proxy.example.com:8080"),
            ("http://legacy-user:@proxy.example.com:8080", ALLOWED_PROXY),
        ):
            with self.subTest(server=server):
                summary = ProxyPersonaStore._summary("empty", {"server": server, "password": None})
                self.assertFalse(summary["has_password"])
                self.assertEqual(summary["server"], shown)

    def test_summary_reads_a_scheme_only_at_the_start_of_a_server(self) -> None:
        # Scheme-less, with "://" in its query: read as a netloc all the same, so its credentials are found.
        server = "legacy-user:legacy-pass@proxy.example.com:8080/?next=http://elsewhere.example"

        summary = ProxyPersonaStore._summary("query", {"server": server, "password": None})

        self.assertTrue(summary["has_password"])
        self.assertNotIn("legacy-user", str(summary))
        self.assertNotIn("legacy-pass", str(summary))

    async def test_marked_entry_the_parser_refuses_is_refused_without_naming_its_server(self) -> None:
        # Hand edits of entries saved through the API: a host the parser quotes in its message, and a port that does
        # not parse, each beside credentials.
        for server in (
            "http://leakuser:leakpass@ｌｅａｋｈｏｓｔ.example:8080",
            "http://leakuser:leakpass@leakhost.example:badport",
        ):
            with self.subTest(server=server):
                persona = {"server": server, "saved_through": "api"}
                self.personas.write_text(json.dumps({"p": persona}, ensure_ascii=False), encoding="utf-8")
                services, browser = _make_services(self._tmp.name, allowed_proxy_hosts="leakhost.example")

                with _every_log_line() as lines:
                    session = await self._tool(services, "browser.create_session", {"proxy_persona": "p"})
                    rest = self._rest(services).post("/sessions", json={"proxy_persona": "p"})

                shown = "\n".join([session.content[0].text, json.dumps(session.structuredContent), rest.text, *lines])
                for word in LEAK_WORDS:
                    self.assertNotIn(word, shown)
                self.assertTrue(session.isError, session.content)
                self.assertEqual(session.structuredContent.get("code"), "not_permitted")
                self.assertEqual(rest.status_code, 403, rest.text)
                browser.new_context.assert_not_awaited()

    def test_summary_strips_credentials_from_a_scheme_less_file_entry(self) -> None:
        server = "legacy-user:legacy-pass@proxy.example.com:8080"
        self.personas.write_text(json.dumps({"legacy": {"server": server}}), encoding="utf-8")
        store = ProxyPersonaStore(self.personas)

        for summary in (store.list_personas()[0], store.get_persona("legacy")):
            with self.subTest(summary=summary["name"]):
                self.assertEqual(summary["server"], "proxy.example.com:8080")
                self.assertTrue(summary["has_password"])
                self.assertNotIn("legacy-user", str(summary))
                self.assertNotIn("legacy-pass", str(summary))

        # Wherever urlsplit does not find the credentials around an "@", the server is not shown at all.
        odd = ProxyPersonaStore._summary("odd", {"server": "http:/legacy-user:legacy-pass@proxy.example.com:8080"})
        self.assertEqual(odd["server"], "[invalid proxy server]")
        self.assertNotIn("legacy-pass", str(odd))
