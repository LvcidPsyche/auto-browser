from __future__ import annotations

import atexit
import base64
import json
import os
import shutil
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from fastapi.testclient import TestClient

_TEST_ROOT = Path(tempfile.mkdtemp(prefix="auto-browser-share-http-"))
atexit.register(lambda: shutil.rmtree(_TEST_ROOT, ignore_errors=True))
for env_name, relative_path in {
    "ARTIFACT_ROOT": "artifacts",
    "UPLOAD_ROOT": "uploads",
    "AUTH_ROOT": "auth",
    "APPROVAL_ROOT": "approvals",
    "AUDIT_ROOT": "audit",
    "SESSION_STORE_ROOT": "sessions",
    "JOB_STORE_ROOT": "jobs",
    "MCP_SESSION_STORE_PATH": "mcp/sessions.json",
    "CRON_STORE_PATH": "crons/crons.json",
    "REMOTE_ACCESS_INFO_PATH": "tunnels/reverse-ssh.json",
}.items():
    os.environ.setdefault(env_name, str(_TEST_ROOT / relative_path))

import app.main as main_module
from app.proxy_personas import ProxyPersonaStore
from app.session_share import SCOPE_OBSERVE, SessionShareManager


class SessionShareManagerTests(unittest.TestCase):
    def test_round_trip_token(self) -> None:
        manager = SessionShareManager(secret="secret123", ttl_minutes=10)

        token = manager.create_token("session-1", ttl_seconds=90)
        payload = manager.validate_token(token["token"])

        self.assertEqual(payload["session_id"], "session-1")
        self.assertEqual(payload["scope"], SCOPE_OBSERVE)
        self.assertGreaterEqual(token["expires_in_seconds"], 89)

    def test_rejects_non_positive_constructor_ttl(self) -> None:
        with self.assertRaisesRegex(ValueError, "ttl_minutes must be positive"):
            SessionShareManager(secret="secret123", ttl_minutes=0)

    def test_rejects_invalid_token_payload_types(self) -> None:
        manager = SessionShareManager(secret="secret123", ttl_minutes=10)
        payload = {"session_id": "session-1", "exp": "not-an-int", "scope": SCOPE_OBSERVE}
        payload_b64 = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
        token = f"{payload_b64}.{manager._sign(payload_b64)}"

        info = manager.token_info(token)

        self.assertFalse(info["valid"])
        self.assertEqual(info["error"], "Invalid token")

    def test_a_signed_payload_that_is_not_an_object_is_invalid(self) -> None:
        # Only a holder of the signing key can make one; token_info raised AttributeError for it.
        manager = SessionShareManager(secret="secret123", ttl_minutes=10)
        for payload in ([1], "session-1", 1, None):
            payload_b64 = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
            token = f"{payload_b64}.{manager._sign(payload_b64)}"
            with self.subTest(payload=payload):
                with self.assertRaisesRegex(ValueError, "invalid share token: payload is not an object"):
                    manager.validate_token(token)
                self.assertEqual(manager.token_info(token), {"valid": False, "error": "Invalid token"})

    def test_a_signed_payload_too_deep_to_read_or_whose_exp_is_infinite_is_invalid(self) -> None:
        # Only a holder of the signing key can make one; token_info raised RecursionError and OverflowError for them.
        manager = SessionShareManager(secret="secret123", ttl_minutes=10)
        depth = 1_000_000  # deeper than json.loads reads on any Python
        infinite = [
            f'{{"session_id": "session-1", "exp": {exp}, "scope": "observe"}}'
            for exp in ("Infinity", "-Infinity", "1e309")
        ]
        for payload in ("[" * depth + "]" * depth, *infinite):
            payload_b64 = base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")
            token = f"{payload_b64}.{manager._sign(payload_b64)}"
            with self.subTest(payload=payload[:60]):
                with self.assertRaisesRegex(ValueError, "^invalid share token: "):
                    manager.validate_token(token)
                self.assertEqual(manager.token_info(token), {"valid": False, "error": "Invalid token"})

    def test_rejects_unsupported_scope(self) -> None:
        manager = SessionShareManager(secret="secret123", ttl_minutes=10)

        with self.assertRaisesRegex(ValueError, "unsupported share scope"):
            manager.create_token("session-1", scope="write")

    def test_rejects_non_positive_custom_ttl(self) -> None:
        manager = SessionShareManager(secret="secret123", ttl_minutes=10)

        with self.assertRaisesRegex(ValueError, "ttl_seconds must be positive"):
            manager.create_token("session-1", ttl_seconds=0)


class ProxyPersonaStoreTests(unittest.TestCase):
    def test_list_personas_sorts_and_skips_invalid_entries(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            path = Path(tempdir) / "proxy-personas.json"
            path.write_text(
                json.dumps(
                    {
                        "z-west": {"server": "http://z.example.com:8080", "description": "Z"},
                        "broken-entry": "not-an-object",
                        "missing-server": {"username": "alice"},
                        "a-east": {"server": " http://a.example.com:8080 ", "password": "secret"},
                    }
                ),
                encoding="utf-8",
            )
            store = ProxyPersonaStore(path)

            personas = store.list_personas()

            self.assertEqual([item["name"] for item in personas], ["a-east", "z-west"])
            self.assertEqual(personas[0]["server"], "http://a.example.com:8080")
            self.assertTrue(personas[0]["has_password"])

    def test_set_persona_normalizes_values_and_delete_removes_it(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            path = Path(tempdir) / "proxy-personas.json"
            store = ProxyPersonaStore(path, allowed_proxy_hosts="http://proxy.example.com:8080")

            summary = store.set_persona(
                " us-east ",
                server=" http://proxy.example.com:8080 ",
                username=" alice ",
                password="",
                description=" primary route ",
            )
            resolved = store.resolve_proxy("us-east")
            deleted = store.delete_persona("us-east")

            self.assertEqual(summary["name"], "us-east")
            self.assertEqual(summary["server"], "http://proxy.example.com:8080")
            self.assertEqual(summary["username"], "alice")
            self.assertFalse(summary["has_password"])
            self.assertEqual(summary["description"], "primary route")
            self.assertEqual(resolved, {"server": "http://proxy.example.com:8080", "username": "alice"})
            self.assertTrue(deleted)
            self.assertFalse(store.delete_persona("us-east"))


class ShareHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.stack = ExitStack()
        self.stack.enter_context(
            patch.object(main_module, "validate_runtime_policy", return_value=SimpleNamespace(errors=[], warnings=[]))
        )
        for service, method_name in (
            (main_module.manager, "startup"),
            (main_module.manager, "shutdown"),
            (main_module.job_queue, "startup"),
            (main_module.job_queue, "shutdown"),
            (main_module.cron_service, "startup"),
            (main_module.cron_service, "shutdown"),
            (main_module.maintenance, "startup"),
            (main_module.maintenance, "shutdown"),
        ):
            self.stack.enter_context(patch.object(service, method_name, new=AsyncMock()))
        self.client = self.stack.enter_context(TestClient(main_module.app))

    def tearDown(self) -> None:
        self.stack.close()

    def test_share_session_uses_default_ttl_without_body(self) -> None:
        get_session = AsyncMock(return_value=SimpleNamespace(id="session-1"))
        create_token = Mock(wraps=main_module.share_manager.create_token)  # a whole token: its mint is audited

        with (
            patch.object(main_module.manager, "get_session", get_session),
            patch.object(main_module.share_manager, "create_token", create_token),
        ):
            response = self.client.post("/sessions/session-1/share")

        self.assertEqual(response.status_code, 200)
        # None: the manager's default, SHARE_TOKEN_TTL_MINUTES (60 unless set), and not a 60 the route put in its place.
        create_token.assert_called_once_with("session-1", ttl_seconds=None)
        self.assertEqual(response.json()["expires_in_seconds"], main_module.settings.share_token_ttl_minutes * 60)

    def test_share_session_returns_404_for_missing_session(self) -> None:
        get_session = AsyncMock(side_effect=KeyError("missing"))

        with patch.object(main_module.manager, "get_session", get_session):
            response = self.client.post("/sessions/missing/share", json={"ttl_minutes": 15})

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"], "Unknown session")

    def test_shared_observe_returns_404_for_missing_shared_session(self) -> None:
        token_info = Mock(return_value={"valid": True, "session_id": "missing", "scope": SCOPE_OBSERVE})
        observe = AsyncMock(side_effect=KeyError("missing"))

        with (
            patch.object(main_module.share_manager, "token_info", token_info),
            patch.object(main_module.manager, "share_snapshot", observe),
        ):
            response = self.client.get("/share/fake-token/observe")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"], "Unknown session")

    def test_shared_observe_rejects_invalid_token(self) -> None:
        token_info = Mock(return_value={"valid": False, "error": "invalid share token"})

        with patch.object(main_module.share_manager, "token_info", token_info):
            response = self.client.get("/share/fake-token/observe")

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "Invalid token")

    def test_shared_session_page_renders_html_for_valid_token(self) -> None:
        token_info = Mock(return_value={"valid": True, "session_id": "session-1", "scope": SCOPE_OBSERVE})
        get_session = AsyncMock(return_value=SimpleNamespace(id="session-1"))

        with (
            patch.object(main_module.share_manager, "token_info", token_info),
            patch.object(main_module.manager, "get_session", get_session),
        ):
            response = self.client.get("/share/fake-token")

        self.assertEqual(response.status_code, 200)
        self.assertIn("text/html", response.headers["content-type"])
        self.assertIn("Shared Session Observer", response.text)
        self.assertIn('const token = window.location.pathname.split("/").filter(Boolean).pop() || "";', response.text)
        self.assertIn("const observeUrl = `/share/${token}/observe`;", response.text)

    def test_shared_session_page_returns_404_for_missing_session(self) -> None:
        token_info = Mock(return_value={"valid": True, "session_id": "missing", "scope": SCOPE_OBSERVE})
        get_session = AsyncMock(side_effect=KeyError("missing"))

        with (
            patch.object(main_module.share_manager, "token_info", token_info),
            patch.object(main_module.manager, "get_session", get_session),
        ):
            response = self.client.get("/share/fake-token")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"], "Unknown session")

    def test_shared_session_page_rejects_invalid_token(self) -> None:
        token_info = Mock(return_value={"valid": False, "error": "invalid share token"})

        with patch.object(main_module.share_manager, "token_info", token_info):
            response = self.client.get("/share/fake-token")

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "Invalid token")


class ShareLinkRecipientTests(unittest.TestCase):
    """A share link must work for the person it is handed to.

    That person does not hold the API bearer token, so with auth required every
    /share/{token} route answered 401 and the screenshot the page renders came
    from /artifacts, which needs the token too. The share token is now the
    credential for exactly those routes — and, being unauthenticated, they hand
    over only what the viewer renders.
    """

    TOKEN = "t" * 40

    def setUp(self) -> None:
        self.stack = ExitStack()
        self.stack.enter_context(
            patch.object(main_module, "validate_runtime_policy", return_value=SimpleNamespace(errors=[], warnings=[]))
        )
        for service, method_name in (
            (main_module.manager, "startup"),
            (main_module.manager, "shutdown"),
            (main_module.job_queue, "startup"),
            (main_module.job_queue, "shutdown"),
            (main_module.cron_service, "startup"),
            (main_module.cron_service, "shutdown"),
            (main_module.maintenance, "startup"),
            (main_module.maintenance, "shutdown"),
        ):
            self.stack.enter_context(patch.object(service, method_name, new=AsyncMock()))
        # Auth required: the recipient holds a share token, not the API token.
        self.stack.enter_context(patch.object(main_module.settings, "api_bearer_token", self.TOKEN))
        self.client = self.stack.enter_context(TestClient(main_module.app))

        self.session_id = "share-" + os.urandom(4).hex()
        self.session_dir = Path(main_module.settings.artifact_root) / self.session_id
        self.session_dir.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.session_dir, True)
        self.shot = self.session_dir / "20260101T000000000000Z-observe.png"
        self.shot.write_bytes(b"\x89PNG\r\n\x1a\nfake")
        self.token = main_module.share_manager.create_token(self.session_id)["token"]

    def tearDown(self) -> None:
        self.stack.close()

    def _snapshot(self):
        observe = AsyncMock(
            return_value={
                "session": {"id": self.session_id},
                "url": "https://example.com/dash",
                "title": "Dashboard",
                "screenshot_path": str(self.shot),
                "screenshot_url": f"/artifacts/{self.session_id}/{self.shot.name}",
                "interactables": [{"id": "secret-field"}],
                "text_excerpt": "account balance 1,234",
                "console_messages": ["token=abc"],
            }
        )
        return patch.object(main_module.manager, "share_snapshot", observe)

    def test_a_recipient_without_the_api_token_can_view_and_poll(self) -> None:
        with (
            self._snapshot(),
            patch.object(main_module.manager, "get_session", AsyncMock(return_value=SimpleNamespace(id="x"))),
        ):
            page = self.client.get(f"/share/{self.token}")
            observed = self.client.get(f"/share/{self.token}/observe")

        self.assertEqual(page.status_code, 200)
        self.assertEqual(observed.status_code, 200)
        payload = observed.json()
        self.assertEqual(payload["title"], "Dashboard")
        self.assertEqual(payload["session"], {"id": self.session_id})
        # Only what the viewer renders — no DOM text, interactables or console.
        self.assertEqual(set(payload), {"session", "url", "title", "screenshot_url"})
        self.assertEqual(payload["screenshot_url"], f"/share/{self.token}/screenshots/{self.shot.name}")

        image = self.client.get(payload["screenshot_url"] + "?ts=1")
        self.assertEqual(image.status_code, 200)
        self.assertEqual(image.headers["content-type"], "image/png")
        self.assertEqual(image.content, self.shot.read_bytes())

    def test_the_api_itself_still_needs_the_bearer_token(self) -> None:
        self.assertEqual(self.client.post(f"/sessions/{self.session_id}/share").status_code, 401)
        self.assertEqual(self.client.get(f"/artifacts/{self.session_id}/{self.shot.name}").status_code, 401)
        self.assertEqual(self.client.get("/sessions").status_code, 401)

    def test_screenshots_are_limited_to_the_shared_session(self) -> None:
        other_dir = Path(main_module.settings.artifact_root) / (self.session_id + "-other")
        other_dir.mkdir()
        self.addCleanup(shutil.rmtree, other_dir, True)
        (other_dir / "secret.png").write_bytes(b"png")
        (self.session_dir / "actions.jsonl").write_text("{}", encoding="utf-8")

        for name, expected in (
            ("secret.png", 404),  # exists, but in another session's directory
            ("actions.jsonl", 404),  # in this session, but not a screenshot
            ("..%2Fsecret.png", 404),
            (".hidden.png", 400),
        ):
            with self.subTest(name=name):
                response = self.client.get(f"/share/{self.token}/screenshots/{name}")
                self.assertEqual(response.status_code, expected)

    def test_bad_tokens_are_refused_not_crashed_on(self) -> None:
        payload_b64 = self.token.split(".")[0]
        # Flip the signature's last hex digit. Always writing "0" left the token
        # unchanged, and valid, whenever the signature already ended in 0.
        tampered = self.token[:-1] + ("1" if self.token.endswith("0") else "0")
        self.assertNotEqual(tampered, self.token)
        for token in ("garbage", f"{payload_b64}.é" + "0" * 31, tampered):
            with self.subTest(token=token):
                self.assertEqual(self.client.get(f"/share/{token}/observe").status_code, 403)
                self.assertEqual(self.client.get(f"/share/{token}/screenshots/{self.shot.name}").status_code, 403)

    def test_required_operator_header_does_not_apply_to_recipients(self) -> None:
        with (
            patch.object(main_module.settings, "require_operator_id", True),
            self._snapshot(),
        ):
            response = self.client.get(f"/share/{self.token}/observe")

        self.assertEqual(response.status_code, 200)


if __name__ == "__main__":
    unittest.main()
