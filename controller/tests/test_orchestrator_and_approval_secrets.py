"""Red-first regression tests for PR 4: orchestrator secret redaction (3-1) and approval secret storage (3-2)."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.agent_jobs import AgentJobStore
from app.approvals import CONTROLLER_SCOPE, SENSITIVE_TEXT_PREFIX, ApprovalRequiredError, ApprovalStore
from app.models import (
    ApprovalFieldRead,
    ApprovalKind,
    ApprovalRecord,
    BrowserActionDecision,
    OperatorIdentity,
)
from app.orchestrator import BrowserOrchestrator
from app.providers.base import ProviderDecision
from app.session_ownership import acting_as
from app.utils import UTC, utc_now

SECRET = "SuperSecret-Pass-98765!"
# What refuses the agent's own approval of an action an operator rejected (ApprovalStore.decide).
REFUSED = "an operator rejected this action"
ALICE = OperatorIdentity(id="alice", source="token")
BOB = OperatorIdentity(id="bob", source="token")
# The id of a record as 1.17.0 stored it (_stored_by_1_17_0).
LEGACY_ID = "0123456789ab"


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


class OperatorRejectionAfterRestartTests(unittest.IsolatedAsyncioTestCase):
    """An operator's rejection of a type whose text is kept as a digest still stops the agent's own approval of the
    same action (decided_via="agent", what AUTONOMOUS_APPROVALS uses) after a restart, though the key is per process.
    """

    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    async def asyncTearDown(self) -> None:
        self._tmp.cleanup()

    async def _start(self, name: str, *, sqlite: bool = True, retention_days: float = 0) -> ApprovalStore:
        """A store over ``name``'s approvals, started; started again over the same name, a restart. On the backend
        asked for: a SQLite that failed to start would leave the file store standing in for it."""
        db_path = self.root / name / "approvals.sqlite3" if sqlite else None
        store = ApprovalStore(self.root / name / "approvals", db_path=db_path, retention_days=retention_days)
        await store.startup()
        self.assertIs(store._primary, store.sqlite_store if sqlite else store.file_store)
        return store

    def _stored_by_1_17_0(self, name: str, text: str = SECRET) -> None:
        """An operator's rejection of a type of ``text`` into #pin as 1.17.0 stored it: the text plain, and no word of
        how its field read, so it loads as unread and the next start digests it (_digest_legacy_secret_texts)."""
        now = utc_now()
        record = {
            "id": LEGACY_ID,
            "session_id": "sess-1",
            "kind": "write",
            "status": "rejected",
            "created_at": now,
            "updated_at": now,
            "reason": "r",
            "action": self._type_action(text=text).model_dump(mode="json"),
            "observation": None,
            "decision_comment": "operator says no",
            "decided_at": now,
            "decided_via": "operator",
            "owner": None,
            "origin": "action",
        }
        approvals = self.root / name / "approvals"
        approvals.mkdir(parents=True)
        (approvals / f"{LEGACY_ID}.json").write_text(json.dumps(record), encoding="utf-8")

    @staticmethod
    def _type_action(*, text: str = SECRET, sensitive: bool = False, **target: str) -> BrowserActionDecision:
        return BrowserActionDecision(
            action="type",
            text=text,
            sensitive=sensitive,
            reason="enter code",
            risk_category="write",
            **(target or {"selector": "#pin"}),
        )

    @staticmethod
    async def _ask(
        store: ApprovalStore,
        action: BrowserActionDecision,
        *,
        session_id: str = "sess-1",
        kind: ApprovalKind = "write",
        field_read: ApprovalFieldRead = "secret",
    ) -> ApprovalRecord:
        return await store.create_or_reuse_pending(
            session_id=session_id, kind=kind, reason="type", action=action, field_read=field_read
        )

    async def _reject(self, store: ApprovalStore, action: BrowserActionDecision, **asked) -> None:
        approval = await self._ask(store, action, **asked)
        await store.reject(approval.id, comment="operator says no")

    async def _agent_decides(self, store: ApprovalStore, action: BrowserActionDecision, **asked) -> str:
        """What the agent's own approval of ``action``, asked for anew, comes to: "approved", or its refusal."""
        approval = await self._ask(store, action, **asked)
        try:
            return (await store.approve(approval.id, comment="agent", decided_via="agent")).status
        except PermissionError as exc:
            return str(exc)

    async def test_an_operators_rejection_stops_the_agent_with_or_without_a_restart(self) -> None:
        # The file store and SQLite, with and without a restart, for each text kept as a digest: a non-sensitive
        # type into a field read as secret or unread, and a sensitive one. Before, a restart let the agent approve.
        for sqlite in (False, True):
            for restart in (False, True):
                for sensitive, field_read in ((False, "secret"), (False, "unread"), (True, "plain")):
                    with self.subTest(sqlite=sqlite, restart=restart, sensitive=sensitive, field_read=field_read):
                        name = f"{sqlite}-{restart}-{sensitive}-{field_read}"
                        action = self._type_action(sensitive=sensitive)
                        store = await self._start(name, sqlite=sqlite)
                        await self._reject(store, action, field_read=field_read)
                        if restart:
                            store = await self._start(name, sqlite=sqlite)

                        self.assertRegex(await self._agent_decides(store, action, field_read=field_read), REFUSED)

    async def test_after_a_restart_a_rejection_in_another_session_does_not_stop_the_agent(self) -> None:
        store = await self._start("session")
        await self._reject(store, self._type_action(), session_id="sess-1")
        store = await self._start("session")

        self.assertEqual(await self._agent_decides(store, self._type_action(), session_id="sess-2"), "approved")

    async def test_after_a_restart_a_rejection_of_another_kind_does_not_stop_the_agent(self) -> None:
        store = await self._start("kind")
        await self._reject(store, self._type_action(), kind="write")
        store = await self._start("kind")

        self.assertEqual(await self._agent_decides(store, self._type_action(), kind="account_change"), "approved")

    async def test_after_a_restart_a_rejection_of_a_type_into_another_field_does_not_stop_the_agent(self) -> None:
        for name, target in (("selector", {"selector": "#other"}), ("element_id", {"element_id": "el-7"})):
            with self.subTest(target=name):
                store = await self._start(name)
                await self._reject(store, self._type_action())
                store = await self._start(name)

                self.assertEqual(await self._agent_decides(store, self._type_action(**target)), "approved")

    async def test_after_a_restart_in_controller_scope_only_the_requesters_own_rejection_stops_their_agent(
        self,
    ) -> None:
        for rejected_by, decided in ((BOB, "^approved$"), (ALICE, REFUSED)):
            with self.subTest(rejected_by=rejected_by.id):
                store = await self._start(rejected_by.id)
                with acting_as(rejected_by):
                    await self._reject(store, self._type_action(), session_id=CONTROLLER_SCOPE)
                store = await self._start(rejected_by.id)

                with acting_as(ALICE):
                    self.assertRegex(
                        await self._agent_decides(store, self._type_action(), session_id=CONTROLLER_SCOPE), decided
                    )

    async def test_after_a_restart_an_operator_can_still_approve_what_an_operator_rejected(self) -> None:
        for sqlite in (False, True):
            with self.subTest(sqlite=sqlite):
                name = f"operator-{sqlite}"
                store = await self._start(name, sqlite=sqlite)
                await self._reject(store, self._type_action())
                store = await self._start(name, sqlite=sqlite)
                asked = await self._ask(store, self._type_action())

                approved = await store.approve(asked.id, comment="operator says yes")

                self.assertEqual(approved.status, "approved")
                self.assertEqual(store.executable_action(approved).text, SECRET)

    async def test_another_text_into_the_same_field_waits_for_an_operator_only_once_the_rejection_cannot_be_read(
        self,
    ) -> None:
        store = await self._start("text")
        await self._reject(store, self._type_action(text="first-text"))
        # The process that digested the rejected text tells another text apart from it, as before.
        self.assertEqual(await self._agent_decides(store, self._type_action(text="second-text")), "approved")
        store = await self._start("text")

        # A later one cannot, and a rejection only ever restricts: the agent's approval waits for an operator.
        self.assertRegex(await self._agent_decides(store, self._type_action(text="third-text")), REFUSED)

    async def test_a_plain_rejection_stored_before_1_18_0_still_stops_the_agent_after_the_start_that_digested_it(
        self,
    ) -> None:
        # The first start digests it under that start's key, and the next start cannot read it.
        for sqlite in (False, True):
            for field_read in ("plain", "secret", "unread"):
                with self.subTest(sqlite=sqlite, field_read=field_read):
                    name = f"legacy-{sqlite}-{field_read}"
                    self._stored_by_1_17_0(name)
                    first = await self._start(name, sqlite=sqlite)
                    digested = await first.get(LEGACY_ID)
                    self.assertTrue((digested.action.text or "").startswith(SENSITIVE_TEXT_PREFIX))
                    store = await self._start(name, sqlite=sqlite)

                    decided = await self._agent_decides(store, self._type_action(), field_read=field_read)

                    self.assertRegex(decided, REFUSED)

    async def test_a_rejection_this_process_digested_is_told_apart_from_another_text_however_it_was_written(
        self,
    ) -> None:
        # Its digest is this process's whether the record was written digested when asked for, when asked again
        # where the field read secret (escalated), or by the startup migration.
        store = await self._start("created")
        await self._reject(store, self._type_action())
        self.assertEqual(await self._agent_decides(store, self._type_action(text="other-text")), "approved")

        store = await self._start("escalated")
        first = await self._ask(store, self._type_action(), field_read="plain")
        escalated = await self._ask(store, self._type_action(), field_read="secret")
        self.assertEqual(escalated.id, first.id)
        self.assertTrue((escalated.action.text or "").startswith(SENSITIVE_TEXT_PREFIX))
        await store.reject(escalated.id, comment="operator says no")
        self.assertEqual(await self._agent_decides(store, self._type_action(text="other-text")), "approved")

        self._stored_by_1_17_0("migrated")
        store = await self._start("migrated")
        self.assertEqual(await self._agent_decides(store, self._type_action(text="other-text")), "approved")

    async def test_a_text_hashed_only_to_be_compared_leaves_no_digest_behind(self) -> None:
        store = await self._start("compared")
        asked = await self._ask(store, self._type_action())
        await store.reject(asked.id, comment="operator says no")
        kept = set(store._own_text_digests)
        self.assertEqual(len(kept), 1)

        self.assertFalse(store.covers(asked, self._type_action(text="compared-text")))
        # Compared with the rejected digest, then written plain: its field read plain.
        plain = self._type_action(text="plain-text")
        self.assertEqual(await self._agent_decides(store, plain, field_read="plain"), "approved")

        self.assertEqual(store._own_text_digests, kept)

    async def test_a_digest_goes_with_the_last_record_that_holds_it_when_the_retention_removes_records(self) -> None:
        store = await self._start("retention", retention_days=30)
        await self._reject(store, self._type_action(), session_id="sess-old")
        await self._reject(store, self._type_action(text="shared-text"), session_id="sess-old")
        # The same text in another session: the same digest, in a record the retention keeps.
        await self._reject(store, self._type_action(text="shared-text"), session_id="sess-new")
        records = await store.list(status="rejected")
        for record in records:
            if record.session_id == "sess-old":
                record.decided_at = (datetime.now(UTC) - timedelta(days=31)).isoformat()
                await store._persist(record)
        (kept,) = [record for record in records if record.session_id == "sess-new"]
        self.assertEqual(len(store._own_text_digests), 2)

        self.assertEqual(await store.prune_decided(), 2)

        self.assertEqual(store._own_text_digests, {(kept.action.text or "").removeprefix(SENSITIVE_TEXT_PREFIX)})

    async def test_a_text_stored_plain_that_reads_like_a_digest_is_compared_as_the_text_it_is(self) -> None:
        # A type into a field read plain keeps its text whatever it says, the digest's marker and 64 hex included:
        # compared as that text in the process that wrote it, and after a restart.
        lookalike = f"{SENSITIVE_TEXT_PREFIX}{'a' * 64}"
        other = self._type_action(text="other-text")
        store = await self._start("lookalike")
        await self._reject(store, self._type_action(text=lookalike), field_read="plain")
        stored = (await store.list(status="rejected"))[0]
        self.assertEqual(stored.action.text, lookalike)
        self.assertEqual(await self._agent_decides(store, other, field_read="plain"), "approved")
        store = await self._start("lookalike")

        self.assertEqual(await self._agent_decides(store, other, field_read="plain"), "approved")

    async def test_a_text_kept_digested_that_is_no_digest_is_compared_as_the_text_it_is(self) -> None:
        # Stored by 1.17.0 with the digest's marker before something that is no digest of 64 lowercase hex: the
        # migration leaves a text with the marker as it is, so it stays what it was typed as.
        for suffix in ("not-a-digest", "A" * 64, "a" * 63, "a" * 65):
            with self.subTest(suffix=suffix):
                name = f"marker-{len(suffix)}-{suffix[0]}"
                self._stored_by_1_17_0(name, text=f"{SENSITIVE_TEXT_PREFIX}{suffix}")
                store = await self._start(name)

                self.assertEqual(await self._agent_decides(store, self._type_action(text="other-text")), "approved")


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
            sentinel_val = "LegacyJobFixture-555!"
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
                                    "decision": {"action": "type", "text": sentinel_val, "sensitive": True},
                                    "raw_text": f'{{"text": "{sentinel_val}"}}',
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
            self.assertNotIn(sentinel_val, after)
            parsed = json.loads(after)
            self.assertEqual(parsed["result"]["steps"][0]["decision"]["text"], "[REDACTED]")
            self.assertIsNone(parsed["result"]["steps"][0]["raw_text"])
