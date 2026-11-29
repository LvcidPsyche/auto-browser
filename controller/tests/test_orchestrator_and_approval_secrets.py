"""Red-first regression tests for PR 4: orchestrator secret redaction (3-1) and approval secret storage (3-2)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.agent_jobs import AgentJobStore
from app.approvals import SENSITIVE_TEXT_PREFIX, ApprovalRequiredError, ApprovalStore
from app.models import ApprovalRecord, BrowserActionDecision
from app.orchestrator import BrowserOrchestrator
from app.providers.base import ProviderDecision
from app.utils import utc_now

SECRET = "SuperSecret-Pass-98765!"


class ApprovalSecretStorageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "approvals.sqlite3"
        self.store = ApprovalStore(self.root / "approvals", db_path=self.db_path)
        await self.store.startup()

    async def asyncTearDown(self) -> None:
        self._tmp.cleanup()

    def _type_action(self, *, sensitive: bool = False, text: str = SECRET) -> BrowserActionDecision:
        return BrowserActionDecision(
            action="type",
            selector="#pin",
            text=text,
            sensitive=sensitive,
            reason="enter code",
            risk_category="write",
        )

    async def test_non_sensitive_secret_or_unread_approval_hashes_text_on_disk_and_still_matches(self) -> None:
        for field_read in ("secret", "unread"):
            with self.subTest(field_read=field_read):
                action = self._type_action(sensitive=False, text=f"{SECRET}-{field_read}")
                created = await self.store.create_or_reuse_pending(
                    session_id=f"sess-{field_read}",
                    kind="write",
                    reason="type secret",
                    action=action,
                    field_read=field_read,
                )

                # On disk (JSON file + SQLite raw bytes): ZERO plaintext secret
                self.assertTrue((created.action.text or "").startswith(SENSITIVE_TEXT_PREFIX))
                file_bytes = (self.root / "approvals" / f"{created.id}.json").read_bytes()
                db_bytes = self.db_path.read_bytes()
                self.assertNotIn(action.text.encode("utf-8"), file_bytes)
                self.assertNotIn(action.text.encode("utf-8"), db_bytes)

                # Approval matching MUST STILL SUCCEED (covers + reuse + require_approved + executable_action)
                self.assertTrue(self.store.covers(created, action))
                self.assertFalse(self.store.covers(created, self._type_action(sensitive=False, text="wrong-secret")))

                reused = await self.store.create_or_reuse_pending(
                    session_id=f"sess-{field_read}",
                    kind="write",
                    reason="type secret",
                    action=action,
                    field_read=field_read,
                )
                self.assertEqual(reused.id, created.id)

                approved = await self.store.approve(created.id)
                restored = self.store.executable_action(approved)
                self.assertEqual(restored.text, action.text)

    async def test_plain_to_secret_escalation_on_reuse_digests_on_disk_and_holds_in_memory(self) -> None:
        action = self._type_action(sensitive=False, text="EscalatedSecret-42")
        first = await self.store.create_or_reuse_pending(
            session_id="sess-esc",
            kind="write",
            reason="type",
            action=action,
            field_read="plain",
        )
        self.assertEqual(first.action.text, "EscalatedSecret-42")

        second = await self.store.create_or_reuse_pending(
            session_id="sess-esc",
            kind="write",
            reason="type",
            action=action,
            field_read="secret",
        )
        self.assertEqual(second.id, first.id)
        self.assertTrue((second.action.text or "").startswith(SENSITIVE_TEXT_PREFIX))
        file_bytes = (self.root / "approvals" / f"{second.id}.json").read_bytes()
        self.assertNotIn(b"EscalatedSecret-42", file_bytes)
        self.assertTrue(self.store.covers(second, action))
        self.assertEqual(self.store.executable_action(second).text, "EscalatedSecret-42")

    async def test_restart_clears_held_text_and_raises_permission_error(self) -> None:
        action = self._type_action(sensitive=False, text="RestartSecret-99")
        created = await self.store.create_or_reuse_pending(
            session_id="sess-restart",
            kind="write",
            reason="type",
            action=action,
            field_read="secret",
        )
        await self.store.approve(created.id)

        restarted = ApprovalStore(self.root / "approvals", db_path=self.db_path)
        await restarted.startup()
        loaded = await restarted.get(created.id)
        with self.assertRaisesRegex(PermissionError, "no longer holds"):
            restarted.executable_action(loaded)

    async def test_startup_migration_digests_legacy_plaintext_secret_approvals_and_vacuums_sqlite(self) -> None:
        # Plant a pre-1.19.1 record holding plaintext on disk AND in SQLite (field_read="secret", sensitive=False)
        legacy_secret = "LegacyPre1191Password!"
        now = utc_now()
        legacy = ApprovalRecord(
            id="legacy123456",
            session_id="sess-old",
            kind="write",
            status="executed",
            created_at=now,
            updated_at=now,
            reason="old approval",
            action=self._type_action(sensitive=False, text=legacy_secret),
            field_read="secret",
        )
        await self.store.file_store.upsert(legacy)
        assert self.store.sqlite_store is not None
        await self.store.sqlite_store.upsert(legacy)
        self.assertIn(legacy_secret.encode("utf-8"), self.db_path.read_bytes())

        migrated = ApprovalStore(self.root / "approvals", db_path=self.db_path)
        await migrated.startup()

        loaded = await migrated.get("legacy123456")
        self.assertTrue((loaded.action.text or "").startswith(SENSITIVE_TEXT_PREFIX))
        self.assertNotIn(legacy_secret.encode("utf-8"), (self.root / "approvals" / "legacy123456.json").read_bytes())
        # SQLite secure_delete + VACUUM + wal_checkpoint(TRUNCATE) removes plaintext bytes without manual intervention
        self.assertNotIn(legacy_secret.encode("utf-8"), self.db_path.read_bytes())
        wal = self.db_path.with_name(self.db_path.name + "-wal")
        if wal.exists():
            self.assertNotIn(legacy_secret.encode("utf-8"), wal.read_bytes())

    async def test_caller_forged_digest_prefix_never_matches_stored_approval(self) -> None:
        action = self._type_action(sensitive=False, text="RealSecret-777")
        created = await self.store.create_or_reuse_pending(
            session_id="sess-forge",
            kind="write",
            reason="type",
            action=action,
            field_read="secret",
        )
        forged = self._type_action(sensitive=False, text=created.action.text or "")
        self.assertFalse(self.store.covers(created, forged))

    async def test_operator_rejection_blocks_agent_approval_across_unread_and_plain_formats(self) -> None:
        action = self._type_action(sensitive=False, text="RejectedSecret-888")
        first = await self.store.create_or_reuse_pending(
            session_id="sess-rej",
            kind="write",
            reason="type",
            action=action,
            field_read="unread",
        )
        await self.store.reject(first.id, comment="no")

        # Agent re-asks when field now reads plain (stored unhashed) -> autonomous approval MUST still be blocked
        second = await self.store.create_or_reuse_pending(
            session_id="sess-rej",
            kind="write",
            reason="type",
            action=action,
            field_read="plain",
        )
        with self.assertRaisesRegex(PermissionError, "rejected"):
            await self.store.approve(second.id, decided_via="agent")


class OrchestratorSecretRedactionTests(unittest.IsolatedAsyncioTestCase):
    async def test_sensitive_and_text_redacted_steps_redact_response_jsonl_and_raw_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            artifact_dir = Path(tmp) / "artifacts" / "sess-1"
            artifact_dir.mkdir(parents=True)
            session = SimpleNamespace(id="sess-1", artifact_dir=artifact_dir)

            for case, sensitive, execution in (
                ("sensitive_flag", True, {"action": "type", "ok": True}),
                ("text_redacted_target", False, {"action": "type", "target": {"text_redacted": True}}),
            ):
                with self.subTest(case=case):
                    secret_val = f"OrchSecret-{case}-123!"
                    decision = BrowserActionDecision(
                        action="type",
                        selector="#pw",
                        text=secret_val,
                        sensitive=sensitive,
                        reason=f"type credential {secret_val}",
                        risk_category="write",
                    )
                    provider = SimpleNamespace(
                        default_model="demo-model",
                        decide=AsyncMock(
                            return_value=ProviderDecision(
                                provider="openai",
                                model="demo-model",
                                decision=decision,
                                raw_text=json.dumps({"action": "type", "text": secret_val}),
                                usage={"total_tokens": 10},
                            )
                        ),
                    )

                    async def append_jsonl(path: Path, payload: dict) -> None:
                        with path.open("a", encoding="utf-8") as fh:
                            fh.write(json.dumps(payload) + "\n")

                    manager = SimpleNamespace(
                        settings=SimpleNamespace(force_governed_approvals=False, autonomous_approvals=False),
                        get_session=AsyncMock(return_value=session),
                        get_session_summary=AsyncMock(return_value={"id": "sess-1", "status": "active"}),
                        observe=AsyncMock(return_value={"url": "https://example.com", "title": "Login"}),
                        execute_decision=AsyncMock(return_value=execution),
                        _append_jsonl=AsyncMock(side_effect=append_jsonl),
                    )
                    registry = SimpleNamespace(get=lambda _name: provider)
                    orch = BrowserOrchestrator(manager=manager, registry=registry)

                    step = await orch.step(session_id="sess-1", provider_name="openai", goal="sign in")

                    self.assertEqual(step.decision.get("text"), "[REDACTED]")
                    self.assertIsNone(step.raw_text)
                    self.assertNotIn(secret_val, json.dumps(step.model_dump()))
                    steps_log = (artifact_dir / "agent_steps.jsonl").read_text(encoding="utf-8")
                    self.assertNotIn(secret_val, steps_log)

    async def test_approval_required_step_redacts_secret_or_unread_field_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            artifact_dir = Path(tmp) / "artifacts" / "sess-2"
            artifact_dir.mkdir(parents=True)
            session = SimpleNamespace(id="sess-2", artifact_dir=artifact_dir)
            secret_val = "ApprovalStepSecret-777!"
            decision = BrowserActionDecision(
                action="type",
                selector="#cvv",
                text=secret_val,
                sensitive=False,
                reason="type cvv",
                risk_category="write",
            )
            now = utc_now()
            approval = ApprovalRecord(
                id="ap1234567890",
                session_id="sess-2",
                kind="write",
                status="pending",
                created_at=now,
                updated_at=now,
                reason="approval needed",
                action=decision.model_copy(update={"text": f"{SENSITIVE_TEXT_PREFIX}deadbeef"}),
                field_read="secret",
            )
            provider = SimpleNamespace(
                default_model="demo-model",
                decide=AsyncMock(
                    return_value=ProviderDecision(
                        provider="openai",
                        model="demo-model",
                        decision=decision,
                        raw_text=json.dumps({"action": "type", "text": secret_val}),
                        usage={"total_tokens": 10},
                    )
                ),
            )

            async def append_jsonl(path: Path, payload: dict) -> None:
                with path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(payload) + "\n")

            manager = SimpleNamespace(
                settings=SimpleNamespace(force_governed_approvals=False, autonomous_approvals=False),
                get_session=AsyncMock(return_value=session),
                observe=AsyncMock(return_value={"url": "https://example.com", "title": "Pay"}),
                execute_decision=AsyncMock(side_effect=ApprovalRequiredError(approval)),
                _append_jsonl=AsyncMock(side_effect=append_jsonl),
            )
            orch = BrowserOrchestrator(manager=manager, registry=SimpleNamespace(get=lambda _name: provider))

            step = await orch.step(session_id="sess-2", provider_name="openai", goal="pay")

            self.assertEqual(step.status, "approval_required")
            self.assertEqual(step.decision.get("text"), "[REDACTED]")
            self.assertIsNone(step.raw_text)
            self.assertNotIn(secret_val, (artifact_dir / "agent_steps.jsonl").read_text(encoding="utf-8"))

    async def test_agent_job_store_startup_scrubs_pre_upgrade_sensitive_job_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "jobs"
            root.mkdir(parents=True)
            legacy_secret = "LegacyJobSecret-555!"
            job_file = root / "job123456789.json"
            job_file.write_text(
                json.dumps(
                    {
                        "id": "job123456789",
                        "kind": "agent_run",
                        "session_id": "sess-1",
                        "status": "completed",
                        "created_at": utc_now(),
                        "updated_at": utc_now(),
                        "request": {"provider": "openai", "goal": "login"},
                        "result": {
                            "status": "done",
                            "steps": [
                                {
                                    "status": "acted",
                                    "decision": {"action": "type", "text": legacy_secret, "sensitive": True},
                                    "raw_text": f'{{"text": "{legacy_secret}"}}',
                                }
                            ],
                        },
                    }
                ),
                encoding="utf-8",
            )
            store = AgentJobStore(root)
            # Also plant a corrupt non-UTF-8 job file to prove startup isolates it cleanly without crashing
            (root / "corrupt123456.json").write_bytes(b"\xff\xfe\x00not-utf8")
            await store.startup()

            after = job_file.read_text(encoding="utf-8")
            self.assertNotIn(legacy_secret, after)
            parsed = json.loads(after)
            self.assertEqual(parsed["result"]["steps"][0]["decision"]["text"], "[REDACTED]")
            self.assertIsNone(parsed["result"]["steps"][0]["raw_text"])
