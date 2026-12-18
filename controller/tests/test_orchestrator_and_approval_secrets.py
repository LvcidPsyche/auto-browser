"""Red-first regression tests for PR 4: orchestrator secret redaction (3-1) and approval secret storage (3-2)."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.agent_jobs import AgentJobQueue, AgentJobStore
from app.approvals import CONTROLLER_SCOPE, SENSITIVE_TEXT_PREFIX, ApprovalRequiredError, ApprovalStore
from app.models import (
    AgentRunRequest,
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
from tests.test_browser_manager_actions import FakeLocator
from tests.test_witness_evidence_mode import _typing_manager

SECRET = "SuperSecret-Pass-98765!"
# What refuses the agent's own approval of an action an operator rejected in controller scope, once the agent pause
# is lifted (ApprovalStore._operator_rejected, through decide).
REFUSED = "an operator rejected this action"
ALICE = OperatorIdentity(id="alice", source="token")
BOB = OperatorIdentity(id="bob", source="token")
# The id of a record as 1.17.0 stored it (_stored_by_1_17_0).
LEGACY_ID = "0123456789ab"


def _type_fixture() -> tuple[BrowserActionDecision, tuple[str, ...]]:
    variants = (SECRET, SECRET.upper(), " ".join(SECRET), SECRET[: len(SECRET) // 2])
    return BrowserActionDecision(
        action="type", selector="#pw", text=SECRET, reason=" / ".join(variants), risk_category="payment"
    ), variants


def _pending_secret_approval(record_id: str, action: BrowserActionDecision) -> ApprovalRecord:
    now = utc_now()
    return ApprovalRecord(
        id=record_id,
        session_id="s1",
        kind="payment",
        status="pending",
        created_at=now,
        updated_at=now,
        reason=action.reason,
        action=action,
        field_read="secret",
    )


async def _append_jsonl(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(payload) + "\n")


def _orchestrator(manager, decision: BrowserActionDecision) -> BrowserOrchestrator:
    provider = SimpleNamespace(
        default_model="demo-model",
        decide=AsyncMock(
            return_value=ProviderDecision(
                provider="openai",
                model="demo-model",
                decision=decision,
                raw_text=decision.model_dump_json(),
                usage=None,
            )
        ),
    )
    manager.observe = AsyncMock(return_value={"url": "https://example.com", "title": "Form"})
    manager.get_session_summary = AsyncMock(return_value={"id": "s1", "status": "active"})
    manager._append_jsonl = _append_jsonl
    return BrowserOrchestrator(manager, registry=SimpleNamespace(get=lambda _name: provider))


async def test_a_start_goes_on_when_the_stored_approvals_pass_raises(tmp_path: Path) -> None:
    action, _ = _type_fixture()
    store = ApprovalStore(tmp_path / "approvals")
    await store.startup()
    await store.file_store.upsert(_pending_secret_approval("d" * 12, action))
    delete = BrowserActionDecision(action="click", reason="delete", selector="#delete", risk_category="destructive")
    rejected = await store.create_or_reuse_pending(session_id="s1", kind="destructive", reason="r", action=delete)
    await store.reject(rejected.id, comment="no")
    restarted = ApprovalStore(tmp_path / "approvals")

    with patch.object(restarted, "_stored_action", side_effect=RuntimeError("unexpected")) as stored_action:
        await restarted.startup()

    stored_action.assert_called()

    assert (await restarted.get("d" * 12)).status == "pending"
    # The rest of the start ran: the agent pause is read back.
    assert restarted.agent_pause()["paused_by"] == (rejected.id,)


async def test_approval_startup_protects_stored_reasons(tmp_path: Path) -> None:
    action, variants = _type_fixture()
    root, db = tmp_path / "approvals", tmp_path / "state.sqlite3"
    store = ApprovalStore(root, db_path=db)
    await store.startup()
    file_record = _pending_secret_approval("a" * 12, action)
    sqlite_record = file_record.model_copy(
        update={
            "id": "b" * 12,
            "action": action.model_copy(update={"text": SENSITIVE_TEXT_PREFIX + "b" * 64}),
        }
    )
    plain = file_record.model_copy(update={"id": "c" * 12, "field_read": "plain"})
    await store.file_store.upsert(file_record)
    await store.file_store.upsert(plain)
    await store.sqlite_store.upsert(sqlite_record)

    with patch.object(store.sqlite_store, "startup", side_effect=OSError("unavailable")):
        await store.startup()
    from_file = await store.get(file_record.id)
    await store.startup()
    for record in (from_file, await store.sqlite_store.get(file_record.id), await store.get(sqlite_record.id)):
        assert not any(variant in record.model_dump_json() for variant in variants)
        assert record.reason == record.action.reason == "[REDACTED]"
        assert record.status == "pending" and record.updated_at == file_record.updated_at
    assert (await store.get(sqlite_record.id)).action.text == sqlite_record.action.text
    assert await store.get(plain.id) == plain


async def _a_secret_in_sqlite_only(tmp_path: Path) -> tuple[ApprovalStore, ApprovalRecord, tuple[str, ...]]:
    """A started store over a file root and SQLite, and an approval of a secret type that SQLite alone holds."""
    action, variants = _type_fixture()
    store = ApprovalStore(tmp_path / "approvals", db_path=tmp_path / "state.sqlite3")
    await store.startup()
    record = _pending_secret_approval("e" * 12, action)
    await store.sqlite_store.upsert(record)
    return store, record, variants


def _protected(stored: ApprovalRecord, variants: tuple[str, ...]) -> bool:
    return (
        stored.reason == stored.action.reason == "[REDACTED]"
        and (stored.action.text or "").startswith(SENSITIVE_TEXT_PREFIX)
        and not any(variant in stored.model_dump_json() for variant in variants)
    )


async def test_a_start_whose_sqlite_could_not_catch_up_still_protects_the_records_sqlite_holds(tmp_path: Path) -> None:
    store, record, variants = await _a_secret_in_sqlite_only(tmp_path)

    with patch.object(store, "_catch_sqlite_up", side_effect=RuntimeError("behind")):
        await store.startup()

    assert store._primary is store.file_store
    assert _protected(await store.sqlite_store.get(record.id), variants)


async def test_a_start_whose_sqlite_did_not_start_leaves_its_records_for_the_next_start(tmp_path: Path) -> None:
    store, record, variants = await _a_secret_in_sqlite_only(tmp_path)

    with patch.object(store.sqlite_store, "startup", side_effect=OSError("unavailable")):
        await store.startup()

    left = await store.sqlite_store.get(record.id)
    assert (left.reason, left.action.text) == (record.reason, record.action.text)
    await store.startup()
    assert _protected(await store.sqlite_store.get(record.id), variants)


async def test_job_startup_protects_approval_and_checkpoint_reasons(tmp_path: Path) -> None:
    action, variants = _type_fixture()
    approval = _pending_secret_approval("a" * 12, action)
    secret_step = {
        "decision": action.model_dump(),
        "execution": {"approval": approval.model_dump()},
        "raw_text": None,
    }
    plain_step = {"decision": {"action": "type", "text": "hello", "reason": "fill in hello"}}
    path = tmp_path / "job.json"
    original = {
        "result": {"steps": [plain_step, secret_step]},
        "checkpoints": [
            {"step_index": 1, "action": "type", "reason": "fill in hello"},
            {"step_index": 2, "action": "type", "reason": action.reason},
        ],
        "request": {"goal": "Fill the form", "context_hints": "Use the test form"},
    }
    path.write_text(json.dumps(original), encoding="utf-8")
    store = AgentJobStore(tmp_path)
    await store.startup()
    protected = path.read_text(encoding="utf-8")
    assert not any(variant in protected for variant in variants)
    saved = json.loads(protected)
    assert saved["result"]["steps"][0] == plain_step
    assert saved["checkpoints"][0] == original["checkpoints"][0]
    assert saved["checkpoints"][1]["reason"] == "[REDACTED]"
    assert saved["request"] == original["request"]
    await store.startup()
    assert path.read_text(encoding="utf-8") == protected


async def test_job_startup_protects_a_type_checkpoint_with_no_result(tmp_path: Path) -> None:
    action, variants = _type_fixture()
    path = tmp_path / "job.json"
    click = {"step_index": 1, "action": "click", "reason": "Open the form"}
    path.write_text(
        json.dumps(
            {
                "result": None,
                "checkpoints": [
                    click,
                    {"step_index": 2, "action": "type", "reason": action.reason},
                ],
            }
        ),
        encoding="utf-8",
    )
    await AgentJobStore(tmp_path).startup()

    protected = path.read_text(encoding="utf-8")
    assert not any(variant in protected for variant in variants)
    assert json.loads(protected)["checkpoints"] == [
        click,
        {
            "step_index": 2,
            "action": "type",
            "reason": "[REDACTED]",
        },
    ]


# What a stored type step typed, and the agent's reason, which quotes it.
TYPED = "4111-1111-1111-1111"
AGENTS_REASON = f"type the card number {TYPED}"
DIGEST = SENSITIVE_TEXT_PREFIX + "a" * 64


def _typed_step(*, text: str = TYPED, raw_text: str | None = "raw", **step: Any) -> dict[str, Any]:
    """A type step as a job file keeps it: the agent's decision and raw answer, and what ``step`` adds."""
    return {"decision": {"action": "type", "text": text, "reason": AGENTS_REASON}, "raw_text": raw_text, **step}


def _with_approval_copy(text: str, *, sensitive: bool) -> dict[str, Any]:
    """A step's execution with the copy of its approval it carries, for a field that read plain."""
    action = {"action": "type", "text": text, "sensitive": sensitive, "reason": AGENTS_REASON}
    return {"approval": {"origin": "action", "field_read": "plain", "reason": AGENTS_REASON, "action": action}}


@pytest.mark.parametrize(
    ("result", "shown_text"),
    [
        pytest.param(
            {"steps": [_typed_step(execution={"target": {"text_redacted": True}})]}, None, id="target-text-redacted"
        ),
        pytest.param({"steps": [_typed_step(text="[REDACTED]", raw_text=None)]}, None, id="text-redacted"),
        pytest.param(
            {"steps": [_typed_step(execution=_with_approval_copy(TYPED, sensitive=True))]},
            "[REDACTED]",
            id="sensitive-approval-copy",
        ),
        pytest.param(
            {"steps": [_typed_step(execution=_with_approval_copy(DIGEST, sensitive=True))]},
            DIGEST,
            id="sensitive-approval-copy-kept-as-a-digest",
        ),
        pytest.param(
            {"steps": [_typed_step(execution=_with_approval_copy(DIGEST, sensitive=False))]},
            "[REDACTED]",
            id="approval-copy-kept-as-a-digest",
        ),
        pytest.param(_typed_step(execution={"text_redacted": True}), None, id="single-step-result"),
    ],
)
async def test_job_startup_hides_the_agents_reason_in_each_stored_step_shape(
    tmp_path: Path, result: dict[str, Any], shown_text: str | None
) -> None:
    path = tmp_path / "job.json"
    path.write_text(json.dumps({"result": result, "checkpoints": []}), encoding="utf-8")

    await AgentJobStore(tmp_path).startup()

    saved = path.read_text(encoding="utf-8")
    assert TYPED not in saved
    saved_result = json.loads(saved)["result"]
    step = saved_result["steps"][0] if "steps" in saved_result else saved_result
    assert step["decision"]["reason"] == "[REDACTED]"
    if shown_text is not None:
        approval = step["execution"]["approval"]
        shown = (approval["action"]["text"], approval["action"]["reason"], approval["reason"])
        assert shown == (shown_text, "[REDACTED]", "[REDACTED]")


async def test_hidden_type_reason_in_run_and_job(tmp_path: Path) -> None:
    decision, variants = _type_fixture()
    manager = _typing_manager(tmp_path)
    manager.execute_decision = AsyncMock(return_value={"action": "type", "target": {"text_redacted": True}})
    orchestrator = _orchestrator(manager, decision)
    args = {"session_id": "s1", "provider_name": "openai", "goal": "Fill the form", "max_steps": 1}
    answer = await orchestrator.run(**args)

    queue = AgentJobQueue(
        orchestrator=orchestrator, store_root=tmp_path / "jobs", session_accessible=AsyncMock(return_value=True)
    )
    await queue.startup()
    try:
        job = await queue.enqueue_run("s1", AgentRunRequest(provider="openai", goal=args["goal"], max_steps=1))
        await asyncio.wait_for(queue.queue.join(), timeout=5)
        result = await queue.get_job(job["id"])
    finally:
        await queue.shutdown()

    artifacts = manager.sessions["s1"].artifact_dir
    step_lines = (artifacts / "agent_steps.jsonl").read_text(encoding="utf-8").splitlines()
    run_lines = (artifacts / "agent_runs.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(step_lines) == len(run_lines) == 2
    for output in (
        answer.model_dump_json(),
        *step_lines,
        *run_lines,
        json.dumps(result["result"]),
        json.dumps(result["checkpoints"]),
    ):
        assert not any(variant in output for variant in variants)
    assert answer.steps[0].decision["reason"] == result["checkpoints"][0]["reason"] == "[REDACTED]"


@pytest.mark.parametrize("mode", ["autonomous", "manual", "governed"])
async def test_approved_type_retains_hidden_output(tmp_path: Path, mode: str) -> None:
    decision, variants = _type_fixture()
    if mode == "governed":
        decision = decision.model_copy(update={"risk_category": "write"})
    manager = _typing_manager(tmp_path)
    await manager.approvals.startup()
    orchestrator = _orchestrator(manager, decision)
    page = manager.sessions["s1"].page
    plain = FakeLocator("#pw", attributes={"type": "text", "name": "note"})
    args = {"session_id": "s1", "provider_name": "openai", "goal": "Fill the form"}

    with patch("asyncio.sleep", new=AsyncMock()):
        if mode == "autonomous":
            manager.settings.autonomous_approvals = True
            approve = manager.approve

            async def approve_and_show_field(*approve_args, **approve_kwargs):
                approved = await approve(*approve_args, **approve_kwargs)
                page.locators["#pw"] = plain
                return approved

            manager.approve = approve_and_show_field
            result = await orchestrator.step(**args)
        else:
            profile = "governed" if mode == "governed" else "fast"
            pending = await orchestrator.step(**args, workflow_profile=profile)
            assert pending.status == "approval_required"
            approval_id = pending.execution["approval_id"]
            await manager.approve(approval_id)
            page.locators["#pw"] = plain
            result = await orchestrator.step(**args, workflow_profile=profile, approval_id=approval_id)

    assert result.status == "acted", result
    assert "".join(call.args[0] for call in page.keyboard.type.await_args_list) == decision.text
    assert result.execution["target"]["text_redacted"] is True
    assert result.decision["reason"] == "[REDACTED]"
    assert not any(variant in result.model_dump_json() for variant in variants)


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
            session_id=CONTROLLER_SCOPE,
            kind="write",
            reason="type",
            action=action,
            field_read="unread",
        )
        await self.store.reject(first.id, comment="no")
        await self.store.lift_agent_pause()  # the request match alone, not the agent pause

        # Agent re-asks when field now reads plain (stored unhashed) -> autonomous approval MUST still be blocked
        second = await self.store.create_or_reuse_pending(
            session_id=CONTROLLER_SCOPE,
            kind="write",
            reason="type",
            action=action,
            field_read="plain",
        )
        with self.assertRaisesRegex(PermissionError, "an operator rejected this action"):
            await self.store.approve(second.id, decided_via="agent")


class OperatorRejectionAfterRestartTests(unittest.IsolatedAsyncioTestCase):
    """An operator's rejection of a type whose text is kept as a digest still stops the agent's own approval of the
    same action (decided_via="agent", what AUTONOMOUS_APPROVALS uses) after a restart, though the key is per process.
    """

    # Where each request is asked for: controller scope, which compares requests once the agent pause is lifted.
    session_id = CONTROLLER_SCOPE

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
        how its field read, so it loads as unread and the next start digests it (_protect_stored_approvals)."""
        now = utc_now()
        record = {
            "id": LEGACY_ID,
            "session_id": self.session_id,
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

    async def _ask(
        self,
        store: ApprovalStore,
        action: BrowserActionDecision,
        *,
        session_id: str | None = None,
        kind: ApprovalKind = "write",
        field_read: ApprovalFieldRead = "secret",
    ) -> ApprovalRecord:
        return await store.create_or_reuse_pending(
            session_id=session_id or self.session_id, kind=kind, reason="type", action=action, field_read=field_read
        )

    async def _reject(self, store: ApprovalStore, action: BrowserActionDecision, **asked) -> None:
        """An operator's rejection of ``action``, with the agent pause lifted: the rejection's own match is left."""
        approval = await self._ask(store, action, **asked)
        await store.reject(approval.id, comment="operator says no")
        await store.lift_agent_pause()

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
        await store.lift_agent_pause()
        self.assertEqual(await self._agent_decides(store, self._type_action(text="other-text")), "approved")

        self._stored_by_1_17_0("migrated")
        store = await self._start("migrated")
        self.assertEqual(await self._agent_decides(store, self._type_action(text="other-text")), "approved")

    async def test_a_text_hashed_only_to_be_compared_leaves_no_digest_behind(self) -> None:
        store = await self._start("compared")
        asked = await self._ask(store, self._type_action())
        await store.reject(asked.id, comment="operator says no")
        await store.lift_agent_pause()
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

                    manager = SimpleNamespace(
                        settings=SimpleNamespace(force_governed_approvals=False, autonomous_approvals=False),
                        get_session=AsyncMock(return_value=session),
                        get_session_summary=AsyncMock(return_value={"id": "sess-1", "status": "active"}),
                        observe=AsyncMock(return_value={"url": "https://example.com", "title": "Login"}),
                        execute_decision=AsyncMock(return_value=execution),
                        _append_jsonl=AsyncMock(side_effect=_append_jsonl),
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

            manager = SimpleNamespace(
                settings=SimpleNamespace(force_governed_approvals=False, autonomous_approvals=False),
                get_session=AsyncMock(return_value=session),
                observe=AsyncMock(return_value={"url": "https://example.com", "title": "Pay"}),
                execute_decision=AsyncMock(side_effect=ApprovalRequiredError(approval)),
                _append_jsonl=AsyncMock(side_effect=_append_jsonl),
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
