"""An operator's rejection pauses the approvals the agent gives itself, controller-wide, from a file of its own.

These tests drive the real manager, store, gateway and action pipeline against a fake page whose clicks and scripts
are counted (tests.test_approval_spend); the interleavings are made with events, not timings.
"""

from __future__ import annotations

import ast
import asyncio
import json
import os
import tempfile
import threading
import unittest
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import Depends, FastAPI

from app.action_errors import BrowserActionError
from app.actions import pipeline
from app.approval_backends import AGENT_PAUSE_FILE
from app.approvals import CONTROLLER_SCOPE, ApprovalRequiredError, ApprovalStore, ServerStateRefusal
from app.cron_service import CronService
from app.harness.iterate import HarnessService
from app.memory_manager import MemoryManager
from app.models import BrowserActionDecision, McpToolCallRequest, OperatorIdentity
from app.orchestrator import BrowserOrchestrator
from app.routes._utils import require_session_access
from app.routes.operations import create_operations_router
from app.session_ownership import acting_as
from app.session_share import SessionShareManager
from tests.test_approval_give_back_window import ClaimWindowBase
from tests.test_approval_spend import SESSION, START_URL, FakePage
from tests.test_autonomous_approvals import ALICE, BOB, DecidingAdapter, add_fake_session
from tests.test_session_ownership import ALICE_BY_HEADER

# Long enough for a loaded machine; what the tests wait on is an event, not a duration.
WAIT_SECONDS = 30
PAY = BrowserActionDecision(action="click", reason="submit payment", selector="#pay", risk_category="payment")
DELETE = BrowserActionDecision(action="click", reason="delete", selector="#delete", risk_category="destructive")
# A request of its own, asked to see whether the agent may approve it.
POST = BrowserActionDecision(action="click", reason="post", selector="#post", risk_category="payment")
# What refuses the agent's own approval while it is paused (ApprovalStore.decide).
PAUSED = "the agent's own approvals are paused"
SUSPENDED = "approval_suspended"
PAUSE_REFERENCES = {
    "lift_agent_pause": {
        ("approvals.py", "ApprovalStore.lift_agent_pause"),
        ("approvals.py", "ApprovalStore._lift_agent_pause"),
        ("browser/services/approvals.py", "BrowserApprovalService.lift_agent_pause"),
        ("browser_manager.py", "BrowserManager.lift_agent_pause"),
        ("routes/operations.py", "create_operations_router.lift_agent_pause"),
    },
    "_lift_agent_pause": {
        ("approvals.py", "ApprovalStore.lift_agent_pause"),
        ("approvals.py", "ApprovalStore._lift_agent_pause"),
    },
    "_write_the_pause": {
        ("approvals.py", "ApprovalStore._write_the_pause"),
        ("approvals.py", "ApprovalStore._lift_agent_pause"),
        ("approvals.py", "ApprovalStore._pause_for"),
        ("approvals.py", "ApprovalStore._unpause_for"),
        ("approvals.py", "ApprovalStore._write_the_pause_holding"),
    },
    "_write_the_pause_holding": {
        ("approvals.py", "ApprovalStore._write_the_pause_holding"),
        ("approvals.py", "ApprovalStore.give_back"),
    },
    "write_agent_pause": {
        ("approval_backends.py", "FileApprovalStore.write_agent_pause"),
        ("approvals.py", "ApprovalStore._write_the_pause"),
    },
    "_pause_for": {("approvals.py", "ApprovalStore._pause_for"), ("approvals.py", "ApprovalStore.decide")},
    "_unpause_for": {("approvals.py", "ApprovalStore._unpause_for"), ("approvals.py", "ApprovalStore.decide")},
}


async def agent_may_approve(store: ApprovalStore) -> bool:
    """Whether the agent's own approval of a new request in ``store`` goes through, or the pause refuses it."""
    asked = await store.create_or_reuse_pending(session_id="s1", kind="payment", reason="r", action=POST)
    try:
        await store.approve(asked.id, decided_via="agent")
    except PermissionError as refused:
        if PAUSED not in str(refused):
            raise
        return False
    return True


class PauseBase(ClaimWindowBase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.settings.autonomous_approvals = True
        self.store = self.manager.approvals
        self.pause_file = Path(self.settings.approval_root) / AGENT_PAUSE_FILE

    async def restart(self) -> None:
        """Start a store anew on the same APPROVAL_ROOT, in the manager's place."""
        self.store = ApprovalStore(
            self.settings.approval_root,
            audit=self.manager.audit,
            rejection_receipt=self.manager.approval_service.rejection_receipt,
            may_use=self.manager.approval_service.may_use,
        )
        await self.store.startup()
        self.manager.approvals = self.store

    async def asked(self, decision: BrowserActionDecision, session_id: str = SESSION) -> str:
        with self.assertRaises(ApprovalRequiredError) as ctx:
            await self.manager.execute_decision(session_id, decision)
        return ctx.exception.approval.id

    async def agent_approves(self, approval_id: str) -> dict[str, Any]:
        return await self.manager.approve(approval_id, comment="mine", decided_via="agent")

    async def assert_paused(self, session_id: str = SESSION) -> None:
        approval_id = await self.asked(POST, session_id)
        with self.assertRaisesRegex(PermissionError, PAUSED):
            await self.agent_approves(approval_id)
        self.assertEqual(await self.status(approval_id), "pending")

    async def assert_not_paused(self) -> None:
        approval_id = await self.asked(POST)
        self.assertEqual((await self.agent_approves(approval_id))["decided_via"], "agent")

    def park_in_the_pipeline(self, approval_id: str) -> tuple[asyncio.Event, asyncio.Event]:
        """Hold the action that claimed ``approval_id`` in the pipeline, before its effect, until ``go`` is set."""
        reached, go = asyncio.Event(), asyncio.Event()

        async def snapshot(*_: Any, **__: Any) -> dict[str, Any]:
            if approval_id in self.store._claims and not go.is_set():
                reached.set()
                await go.wait()
            return {"url": self.page.url}

        self.manager._light_snapshot = snapshot  # type: ignore[method-assign]
        return reached, go

    async def agent_claimed_and_waiting(self) -> tuple[str, asyncio.Event, asyncio.Task]:
        """A click the agent approved itself, claimed and waiting in the pipeline until ``go`` is set."""
        approval_id = await self.asked(PAY)
        await self.agent_approves(approval_id)
        reached, go = self.park_in_the_pipeline(approval_id)
        task = asyncio.create_task(self.manager.execute_decision(SESSION, PAY, approval_id=approval_id))
        await asyncio.wait_for(reached.wait(), WAIT_SECONDS)
        return approval_id, go, task

    def hold_the_write(self, approval_id: str, status: str) -> tuple[asyncio.Event, asyncio.Event]:
        """Hold the store's write of ``approval_id`` as ``status`` until ``release`` is set: (writing, release)."""
        writing, release = asyncio.Event(), asyncio.Event()
        write = self.store._write

        async def held(approval: Any) -> None:
            if approval.id == approval_id and approval.status == status and not release.is_set():
                writing.set()
                await release.wait()
            await write(approval)

        self.store._write = held  # type: ignore[method-assign]
        return writing, release

    def watch_the_effect_gate(self) -> asyncio.Event:
        """Set once the pipeline has passed its effect gate or been refused there."""
        reached = asyncio.Event()
        gate = pipeline.effect_started

        def watched() -> None:
            try:
                gate()
            finally:
                reached.set()

        patcher = patch.object(pipeline, "effect_started", watched)
        patcher.start()
        self.addCleanup(patcher.stop)
        return reached

    async def until(self, condition: Any) -> None:
        deadline = asyncio.get_running_loop().time() + WAIT_SECONDS
        while not condition():
            if asyncio.get_running_loop().time() > deadline:
                self.fail("condition not met")
            await asyncio.sleep(0.01)


class TheRejectionStopsHeldActionsAsItLandsTests(PauseBase):
    async def test_an_action_at_its_effect_while_the_rejection_is_written_does_not_run(self) -> None:
        rejected = await self.asked(DELETE)
        own, go, action = await self.agent_claimed_and_waiting()
        writing, release = self.hold_the_write(rejected, "rejected")
        gate = self.watch_the_effect_gate()
        reject = asyncio.create_task(self.manager.reject(rejected, comment="no"))
        await asyncio.wait_for(writing.wait(), WAIT_SECONDS)

        go.set()
        await asyncio.wait_for(gate.wait(), WAIT_SECONDS)  # at its effect, while the rejection is written
        release.set()
        await asyncio.wait_for(reject, WAIT_SECONDS)

        with self.assertRaises(BrowserActionError) as refused:
            await asyncio.wait_for(action, WAIT_SECONDS)
        self.assertEqual(refused.exception.code, SUSPENDED)
        self.assertEqual(self.page.clicks, 0)
        # Nothing ran: the approval comes back approved, and waits for an operator.
        self.assertEqual(await self.status(own), "approved")


class ScopeTests(PauseBase):
    async def test_a_rejection_in_one_owners_session_pauses_the_agent_in_other_sessions_and_controller_scope(
        self,
    ) -> None:
        for session_id, owner in (("alice-1", "alice"), ("bob-1", "bob")):
            add_fake_session(self.manager, session_id, owner, page=FakePage())
        with acting_as(ALICE):
            await self.manager.reject(await self.asked(DELETE, "alice-1"), comment="no")

        with acting_as(BOB):
            await self.assert_paused("bob-1")
        await self.assert_paused(SESSION)  # a session nobody owns
        asked = await self.store.create_or_reuse_pending(
            session_id=CONTROLLER_SCOPE, kind="payment", reason="r", action=POST
        )
        with self.assertRaisesRegex(PermissionError, PAUSED):
            await self.store.approve(asked.id, decided_via="agent")

    async def test_a_rejection_in_controller_scope_pauses_the_agent_in_a_session(self) -> None:
        asked = await self.store.create_or_reuse_pending(
            session_id=CONTROLLER_SCOPE, kind="destructive", reason="r", action=DELETE
        )
        await self.store.reject(asked.id, comment="no")

        await self.assert_paused()


class PauseFileTests(unittest.IsolatedAsyncioTestCase):
    """Check how startup loads the pause file."""

    async def asyncSetUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "approvals"

    async def started(self) -> ApprovalStore:
        store = ApprovalStore(self.root)
        await store.startup()
        return store

    async def rejected(self, store: ApprovalStore) -> str:
        asked = await store.create_or_reuse_pending(session_id="s1", kind="destructive", reason="r", action=DELETE)
        await store.reject(asked.id, comment="no")
        return asked.id

    async def test_the_pause_is_read_back_at_a_start(self) -> None:
        await self.rejected(await self.started())

        self.assertFalse(await agent_may_approve(await self.started()))

    async def test_a_root_without_a_pause_file_starts_unpaused(self) -> None:
        store = await self.started()
        rejected = await self.rejected(store)
        (self.root / AGENT_PAUSE_FILE).unlink(missing_ok=True)  # A root with no pause file.

        restarted = await self.started()

        self.assertEqual((await restarted.get(rejected)).status, "rejected")
        self.assertTrue(await agent_may_approve(restarted))

    async def test_a_pause_file_that_cannot_be_read_pauses_the_agent_at_a_start(self) -> None:
        cases = {
            "not JSON": "\x00 not json",
            "a field of the wrong type": json.dumps(
                {"version": 1, "paused_by": "a1b2c3", "lifted_at": None, "lifted_by": None}
            ),
            "a field missing": json.dumps({"version": 1, "lifted_at": None, "lifted_by": None}),
        }
        for number, (name, text) in enumerate(cases.items()):
            with self.subTest(case=name):
                root = self.root.parent / f"case-{number}"
                root.mkdir()
                (root / AGENT_PAUSE_FILE).write_text(text, encoding="utf-8")
                store = ApprovalStore(root)

                with self.assertLogs("app.approvals", level="ERROR") as logged:
                    await store.startup()

                self.assertEqual(len(logged.output), 1, logged.output)
                self.assertIn(AGENT_PAUSE_FILE, logged.output[0])
                self.assertFalse(await agent_may_approve(store))


class HeldToolCallTests(PauseBase):
    """A governed tool call the agent approved itself waits before its effect while an operator rejects."""

    async def refused_while_blocked(
        self,
        tool_name: str,
        *,
        block: Any,
        unblock: Any,
        **arguments: Any,
    ) -> None:
        asked = await self.gateway.call_tool(McpToolCallRequest(name=tool_name, arguments=arguments))
        self.assertEqual(asked.structuredContent.get("status"), "approval_required", asked.content[0].text)
        approval_id = asked.structuredContent["approval_id"]
        approved = await self.call("browser.approve_approval", approval_id=approval_id)
        self.assertFalse(approved.isError, approved.content[0].text)
        rejected = await self.asked(DELETE)

        await block()
        try:
            call = asyncio.create_task(
                self.gateway.call_tool(
                    McpToolCallRequest(name=tool_name, arguments={**arguments, "approval_id": approval_id})
                )
            )
            await self.until(lambda: approval_id in self.store._claims)
            await self.manager.reject(rejected, comment="no")
        finally:
            unblock()
        answer = await asyncio.wait_for(call, WAIT_SECONDS)

        self.assertTrue(answer.isError, answer.content[0].text)
        self.assertEqual(answer.structuredContent.get("code"), SUSPENDED, answer.content[0].text)
        # A tool call's approval is spent once its call claims it.
        self.assertEqual(await self.status(approval_id), "executed")

    async def refused_after_a_rejection(self, name: str, **arguments: Any) -> None:
        await self.refused_while_blocked(
            name,
            session_id=SESSION,
            block=self.session.lock.acquire,
            unblock=self.session.lock.release,
            **arguments,
        )

    async def test_a_script_does_not_run(self) -> None:
        await self.refused_after_a_rejection("browser.eval_js", expression="document.title")

        self.assertEqual(self.page.evaluated, [])

    # These two ask for an approval when called governed.
    async def test_a_storage_write_does_not_run(self) -> None:
        await self.refused_after_a_rejection(
            "browser.set_local_storage", key="k", value="v", workflow_profile="governed"
        )

        self.assertEqual(self.page.evaluated, [])

    async def test_a_drag_does_not_run(self) -> None:
        await self.refused_after_a_rejection(
            "browser.drag_drop", source_x=10, source_y=10, target_x=50, target_y=50, workflow_profile="governed"
        )

        self.assertEqual(self.page.clicks, 0)

    async def test_a_memory_profile_delete_does_not_run(self) -> None:
        memory = MemoryManager(Path(self.tempdir.name) / "memory")
        await memory.startup()
        await memory.save("notes", goal_summary="keep me")
        self.manager.memory = memory

        await self.refused_while_blocked(
            "browser.delete_memory_profile",
            profile_name="notes",
            workflow_profile="governed",
            block=memory._lock.acquire,
            unblock=memory._lock.release,
        )

        self.assertIsNotNone(await memory.get("notes"))

    async def test_a_memory_profile_delete_waiting_on_its_read_does_not_run(self) -> None:
        memory = MemoryManager(Path(self.tempdir.name) / "memory")
        await memory.startup()
        await memory.save("notes", goal_summary="keep me")
        self.manager.memory = memory

        reading, release = asyncio.Event(), asyncio.Event()
        original_load = memory._load

        async def paused_load(name: str) -> Any:
            profile = await original_load(name)
            if not release.is_set():
                reading.set()
                await asyncio.wait_for(release.wait(), WAIT_SECONDS)
            return profile

        memory._load = paused_load  # type: ignore[method-assign]
        asked = await self.call("browser.delete_memory_profile", profile_name="notes", workflow_profile="governed")
        approval_id = asked.structuredContent["approval_id"]
        await self.call("browser.approve_approval", approval_id=approval_id)
        rejected = await self.asked(DELETE)

        call = asyncio.create_task(
            self.call(
                "browser.delete_memory_profile",
                profile_name="notes",
                workflow_profile="governed",
                approval_id=approval_id,
            )
        )
        await asyncio.wait_for(reading.wait(), WAIT_SECONDS)
        await self.manager.reject(rejected, comment="no")
        release.set()
        answer = await asyncio.wait_for(call, WAIT_SECONDS)

        self.assertTrue(answer.isError, answer.content[0].text)
        self.assertEqual(answer.structuredContent.get("code"), SUSPENDED, answer.content[0].text)
        self.assertIsNotNone(await original_load("notes"))

    async def test_a_memory_profile_save_does_not_run(self) -> None:
        memory = MemoryManager(Path(self.tempdir.name) / "memory")
        await memory.startup()
        self.manager.memory = memory

        await self.refused_while_blocked(
            "browser.save_memory_profile",
            session_id=SESSION,
            profile_name="fresh",
            goal_summary="do not write",
            workflow_profile="governed",
            block=memory._lock.acquire,
            unblock=memory._lock.release,
        )

        self.assertIsNone(await memory.get("fresh"))

    async def test_a_tab_close_does_not_run(self) -> None:
        second = FakePage()
        second.close = AsyncMock()  # type: ignore[attr-defined]
        self.session.context = SimpleNamespace(pages=[self.page, second])  # type: ignore[assignment]

        await self.refused_after_a_rejection("browser.close_tab", index=1, workflow_profile="governed")

        second.close.assert_not_awaited()

    async def test_a_session_close_does_not_run(self) -> None:
        self.session.context = SimpleNamespace(close=AsyncMock())  # type: ignore[assignment]

        await self.refused_after_a_rejection("browser.close_session", workflow_profile="governed")

        self.assertIn(SESSION, self.manager.sessions)
        self.session.context.close.assert_not_awaited()

    async def test_a_save_auth_state_does_not_run(self) -> None:
        self.manager.auth_state.write_storage_state = AsyncMock()  # type: ignore[method-assign]

        await self.refused_after_a_rejection("browser.save_auth_state", path="state.json", workflow_profile="governed")

        self.manager.auth_state.write_storage_state.assert_not_awaited()
        self.assertFalse((self.session.auth_dir / "state.json").exists())

    async def test_a_save_auth_profile_does_not_run(self) -> None:
        self.manager.auth_state.write_storage_state = AsyncMock()  # type: ignore[method-assign]

        await self.refused_after_a_rejection(
            "browser.save_auth_profile", profile_name="shop", workflow_profile="governed"
        )

        self.manager.auth_state.write_storage_state.assert_not_awaited()
        self.assertFalse(self.manager.auth_profiles.dir("shop", create=False).exists())

    async def test_a_human_takeover_does_not_run(self) -> None:
        blocked, release = asyncio.Event(), asyncio.Event()
        original_summary = self.manager._session_summary

        async def paused_summary(session: Any, **kwargs: Any) -> dict[str, Any]:
            if not release.is_set():
                blocked.set()
                await asyncio.wait_for(release.wait(), WAIT_SECONDS)
            return await original_summary(session, **kwargs)

        self.manager._session_summary = paused_summary  # type: ignore[method-assign]
        asked = await self.call(
            "browser.request_human_takeover", session_id=SESSION, reason="help", workflow_profile="governed"
        )
        approval_id = asked.structuredContent["approval_id"]
        await self.call("browser.approve_approval", approval_id=approval_id)
        rejected = await self.asked(DELETE)

        call = asyncio.create_task(
            self.call(
                "browser.request_human_takeover",
                session_id=SESSION,
                reason="help",
                workflow_profile="governed",
                approval_id=approval_id,
            )
        )
        await asyncio.wait_for(blocked.wait(), WAIT_SECONDS)
        await self.manager.reject(rejected, comment="no")
        release.set()
        answer = await asyncio.wait_for(call, WAIT_SECONDS)

        self.assertTrue(answer.isError, answer.content[0].text)
        self.assertEqual(answer.structuredContent.get("code"), SUSPENDED, answer.content[0].text)
        self.assertEqual(await self.manager.audit.list(event_type="takeover_requested"), [])

    async def test_a_cookie_write_does_not_run(self) -> None:
        add_cookies = AsyncMock()
        self.session.context = SimpleNamespace(add_cookies=add_cookies)  # type: ignore[assignment]
        blocked, release = asyncio.Event(), asyncio.Event()

        async def paused_preflight(*_: Any, **__: Any) -> None:
            blocked.set()
            await asyncio.wait_for(release.wait(), WAIT_SECONDS)

        self.manager._ensure_witness_remote_ready = paused_preflight  # type: ignore[method-assign]
        cookies = [{"name": "sid", "value": "secret", "url": START_URL}]
        asked = await self.call("browser.set_cookies", session_id=SESSION, cookies=cookies, workflow_profile="governed")
        approval_id = asked.structuredContent["approval_id"]
        await self.call("browser.approve_approval", approval_id=approval_id)
        rejected = await self.asked(DELETE)

        call = asyncio.create_task(
            self.call(
                "browser.set_cookies",
                session_id=SESSION,
                cookies=cookies,
                workflow_profile="governed",
                approval_id=approval_id,
            )
        )
        await asyncio.wait_for(blocked.wait(), WAIT_SECONDS)
        await self.manager.reject(rejected, comment="no")
        release.set()
        answer = await asyncio.wait_for(call, WAIT_SECONDS)

        self.assertTrue(answer.isError, answer.content[0].text)
        self.assertEqual(answer.structuredContent.get("code"), SUSPENDED, answer.content[0].text)
        add_cookies.assert_not_awaited()

    async def test_a_session_share_mint_does_not_run(self) -> None:
        share_manager = SessionShareManager(
            secret="test-secret", revocations_path=Path(self.tempdir.name) / "revocations.json"
        )
        self.gateway.share_manager = share_manager

        async def acquire_store_lock() -> None:
            share_manager._store_lock.acquire()

        await self.refused_while_blocked(
            "browser.share_session",
            session_id=SESSION,
            workflow_profile="governed",
            block=acquire_store_lock,
            unblock=share_manager._store_lock.release,
        )

        self.assertEqual(await self.manager.audit.list(event_type="share_minted"), [])

    async def test_a_session_share_revoke_does_not_run(self) -> None:
        share_manager = SessionShareManager(
            secret="test-secret", revocations_path=Path(self.tempdir.name) / "revocations.json"
        )
        token = share_manager.create_token(SESSION)["token"]
        self.gateway.share_manager = share_manager

        async def acquire_store_lock() -> None:
            share_manager._store_lock.acquire()

        await self.refused_while_blocked(
            "browser.revoke_session_share",
            session_id=SESSION,
            workflow_profile="governed",
            block=acquire_store_lock,
            unblock=share_manager._store_lock.release,
        )

        self.assertTrue(share_manager.token_info(token)["valid"])
        self.assertEqual(await self.manager.audit.list(event_type="share_revoked"), [])

    async def test_cron_mutations_do_not_run(self) -> None:
        cron_service = CronService(
            Path(self.tempdir.name) / "crons.json",
            job_queue=SimpleNamespace(enqueue_run=AsyncMock()),
            manager=self.manager,
        )
        existing = await cron_service.create_job(name="daily", goal="check", provider="openai", webhook_enabled=True)
        job_id = existing["id"]
        original_hash = cron_service._load()[job_id]["webhook_key_hash"]
        self.gateway.cron_service = cron_service

        await self.refused_while_blocked(
            "browser.create_cron_job",
            name="new-job",
            goal="check",
            webhook_enabled=True,
            workflow_profile="governed",
            block=cron_service._lock.acquire,
            unblock=cron_service._lock.release,
        )
        self.assertEqual(set(cron_service._load()), {job_id})

        await self.manager.lift_agent_pause()
        await self.refused_while_blocked(
            "browser.rotate_cron_webhook_key",
            job_id=job_id,
            workflow_profile="governed",
            block=cron_service._lock.acquire,
            unblock=cron_service._lock.release,
        )
        self.assertEqual(cron_service._load()[job_id]["webhook_key_hash"], original_hash)

        await self.manager.lift_agent_pause()
        await self.refused_while_blocked(
            "browser.revoke_cron_webhook_key",
            job_id=job_id,
            workflow_profile="governed",
            block=cron_service._lock.acquire,
            unblock=cron_service._lock.release,
        )
        self.assertEqual(cron_service._load()[job_id]["webhook_key_hash"], original_hash)

        await self.manager.lift_agent_pause()
        await self.refused_while_blocked(
            "browser.delete_cron_job",
            job_id=job_id,
            workflow_profile="governed",
            block=cron_service._lock.acquire,
            unblock=cron_service._lock.release,
        )
        self.assertIn(job_id, cron_service._load())

    async def test_a_cron_trigger_does_not_run(self) -> None:
        self.settings.api_bearer_tokens = "alice:token-alice"
        self.manager.create_session = AsyncMock(return_value={"id": "cron-s1"})  # type: ignore[method-assign]
        enqueue_run = AsyncMock(return_value={"id": "agent-job-1"})
        cron_service = CronService(
            Path(self.tempdir.name) / "crons.json",
            job_queue=SimpleNamespace(enqueue_run=enqueue_run),
            manager=self.manager,
        )
        with acting_as(ALICE):
            created = await cron_service.create_job(name="owned", goal="check", provider="openai")
        job_id = created["id"]
        self.gateway.cron_service = cron_service

        refusal_lock = cron_service._refusal_lock(job_id)
        with acting_as(ALICE):
            await self.refused_while_blocked(
                "browser.trigger_cron_job",
                job_id=job_id,
                workflow_profile="governed",
                block=refusal_lock.acquire,
                unblock=refusal_lock.release,
            )

        self.manager.create_session.assert_not_awaited()
        enqueue_run.assert_not_awaited()

    async def test_a_cdp_attach_does_not_run(self) -> None:
        self.settings.browser_sandbox = "auto"
        self.session.owns_browser = True
        self.manager.playwright = SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=AsyncMock()))  # type: ignore[assignment]

        await self.refused_while_blocked(
            "browser.cdp_attach",
            cdp_url="http://127.0.0.1:9222",
            workflow_profile="governed",
            block=self.manager._browser_lock.acquire,
            unblock=self.manager._browser_lock.release,
        )

        self.manager.playwright.chromium.connect_over_cdp.assert_not_awaited()

    async def test_a_shadow_browse_does_not_launch_chromium(self) -> None:
        self.settings.shadow_browse_enabled = True
        launch = AsyncMock()
        self.manager.playwright = SimpleNamespace(chromium=SimpleNamespace(launch=launch))  # type: ignore[assignment]
        self.session.context = SimpleNamespace(storage_state=AsyncMock(return_value={"cookies": [], "origins": []}))  # type: ignore[assignment]

        await self.refused_after_a_rejection("browser.enable_shadow_browse", workflow_profile="governed")

        launch.assert_not_awaited()

    async def test_a_harness_convergence_run_does_not_start(self) -> None:
        harness_root = Path(self.tempdir.name) / "harness"
        harness_service = HarnessService(harness_root)
        self.gateway.harness_service = harness_service

        await self.refused_while_blocked(
            "harness.start_convergence",
            contract={
                "id": "demo",
                "goal": "check",
                "postconditions": [{"kind": "url_contains", "value": "example.com"}],
                "budget": {"max_attempts": 1, "max_steps": 1, "max_wall_seconds": 30},
            },
            mock_final_observation={"url": START_URL},
            workflow_profile="governed",
            block=harness_service._admission.acquire,
            unblock=harness_service._admission.release,
        )

        self.assertEqual(harness_service.list_runs(), [])


class WithdrawalTests(PauseBase):
    async def test_a_withdrawn_rejection_lets_the_agents_held_action_start_as_the_answer_says(self) -> None:
        own, go, action = await self.agent_claimed_and_waiting()
        await self.manager.reject(own, comment="wait")  # it waits on the claim
        answer = await self.manager.approve(own, comment="go ahead after all")

        go.set()
        await asyncio.wait_for(action, WAIT_SECONDS)

        self.assertIn("the action may start", answer["message"])
        self.assertEqual((self.page.clicks, await self.status(own)), (1, "executed"))

    async def test_with_another_rejection_standing_a_withdrawal_says_the_action_does_not_start(self) -> None:
        rejected = await self.asked(DELETE)
        own, go, action = await self.agent_claimed_and_waiting()
        await self.manager.reject(rejected, comment="no")
        await self.manager.reject(own, comment="wait")  # it waits on the claim
        answer = await self.manager.approve(own, comment="go ahead after all")

        go.set()
        with self.assertRaises(BrowserActionError) as refused:
            await asyncio.wait_for(action, WAIT_SECONDS)

        self.assertNotIn("may start", answer["message"])
        self.assertIn("the action is refused before it begins", answer["message"])
        self.assertEqual(refused.exception.code, SUSPENDED)
        self.assertEqual((self.page.clicks, await self.status(own)), (0, "approved"))


class ReapprovalTests(PauseBase):
    async def test_an_operators_approve_of_the_last_rejection_lets_the_agents_held_action_go_on(self) -> None:
        rejected = await self.asked(DELETE)
        own, go, action = await self.agent_claimed_and_waiting()
        await self.manager.reject(rejected, comment="no")
        await self.manager.approve(rejected, comment="yes after all")

        go.set()
        await asyncio.wait_for(action, WAIT_SECONDS)

        self.assertEqual((self.page.clicks, await self.status(own)), (1, "executed"))

    async def test_a_reject_under_an_id_its_record_does_not_hold_is_not_found_and_pauses_nothing(self) -> None:
        rejected = await self.asked(DELETE)
        other_id = "0123456789ab"
        stored = self.pause_file.with_name(f"{rejected}.json")
        stored.with_name(f"{other_id}.json").write_bytes(stored.read_bytes())

        with self.assertRaises(KeyError):
            await self.manager.reject(other_id, comment="no")

        self.assertEqual(await self.status(rejected), "pending")
        self.assertFalse(self.store.agent_pause()["paused"])
        await self.manager.reject(rejected, comment="no")
        self.assertEqual(self.store.agent_pause()["paused_by"], (rejected,))


class WriteFailureTests(PauseBase):
    async def test_a_pause_write_that_fails_on_a_deferred_rejection_is_redone_by_its_give_back(self) -> None:
        _, held, go, action = await self.claimed_and_waiting()

        with patch.object(self.store.file_store, "write_agent_pause", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                await self.manager.reject(held, comment="stop")
        go.set()
        with self.assertRaises(BrowserActionError):
            await asyncio.wait_for(action, WAIT_SECONDS)

        self.assertEqual((self.page.clicks, await self.status(held)), (0, "rejected"))
        await self.restart()
        self.assertEqual(self.store.agent_pause()["paused_by"], (held,))

    async def test_a_deferred_rejection_stops_its_action_with_an_unreadable_pause_file(self) -> None:
        self.pause_file.write_text("pause", encoding="utf-8")
        with self.assertLogs("app.approvals", level="ERROR"):
            await self.restart()
        _, held, go, action = await self.claimed_and_waiting()

        await self.manager.reject(held)
        go.set()
        with self.assertRaises(BrowserActionError):
            await asyncio.wait_for(action, WAIT_SECONDS)

        self.assertEqual((self.page.clicks, await self.status(held)), (0, "rejected"))
        self.assertEqual(self.pause_file.read_text(encoding="utf-8"), "pause")

    async def test_a_rejection_whose_give_back_fails_pauses_the_agent_after_a_restart(self) -> None:
        _, held, go, action = await self.claimed_and_waiting()
        await self.manager.reject(held, comment="stop")  # it waits on the claim
        persist = self.store._persist

        async def failing_persist(approval: Any) -> None:
            if approval.id == held and approval.status == "rejected":
                raise OSError("disk full")
            await persist(approval)

        self.store._persist = failing_persist  # type: ignore[method-assign]
        go.set()
        with self.assertRaises(OSError):
            await asyncio.wait_for(action, WAIT_SECONDS)
        self.store._persist = persist  # type: ignore[method-assign]

        self.assertEqual(await self.status(held), "executed")
        await self.assert_paused()
        await self.restart()
        await self.assert_paused()

    async def test_a_reject_whose_record_cannot_be_written_fails_and_pauses_the_agent(self) -> None:
        rejected = await self.asked(DELETE)
        persist = self.store._persist

        async def failing_persist(approval: Any) -> None:
            if approval.id == rejected and approval.status == "rejected":
                raise OSError("disk full")
            await persist(approval)

        self.store._persist = failing_persist  # type: ignore[method-assign]
        with self.assertRaises(OSError):
            await self.manager.reject(rejected, comment="no")
        self.store._persist = persist  # type: ignore[method-assign]

        self.assertEqual(await self.status(rejected), "pending")
        await self.assert_paused()
        await self.restart()
        await self.assert_paused()

    async def test_a_reject_retried_after_the_pause_file_could_not_be_written_writes_it(self) -> None:
        rejected = await self.asked(DELETE)
        with patch.object(self.store.file_store, "write_agent_pause", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                await self.manager.reject(rejected, comment="no")
        self.assertEqual(await self.status(rejected), "pending")

        await self.manager.reject(rejected, comment="no")

        self.assertEqual(await self.status(rejected), "rejected")
        await self.restart()
        await self.assert_paused()

    async def test_an_approve_whose_record_cannot_be_written_fails_and_leaves_the_agent_paused(self) -> None:
        rejected = await self.asked(DELETE)
        await self.manager.reject(rejected, comment="no")
        persist = self.store._persist

        async def failing_persist(approval: Any) -> None:
            if approval.id == rejected and approval.status == "approved":
                raise OSError("disk full")
            await persist(approval)

        self.store._persist = failing_persist  # type: ignore[method-assign]
        with self.assertRaisesRegex(OSError, "disk full"):
            await self.manager.approve(rejected, comment="yes after all")
        self.store._persist = persist  # type: ignore[method-assign]

        self.assertEqual(await self.status(rejected), "rejected")
        self.assertEqual(self.store.agent_pause()["paused_by"], (rejected,))
        await self.restart()
        self.assertEqual(self.store.agent_pause()["paused_by"], (rejected,))

    async def test_an_approve_whose_pause_write_fails_raises_and_leaves_the_agent_paused(self) -> None:
        rejected = await self.asked(DELETE)
        await self.manager.reject(rejected, comment="no")

        with patch.object(self.store.file_store, "write_agent_pause", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                await self.manager.approve(rejected, comment="yes after all")

        self.assertEqual(await self.status(rejected), "approved")
        self.assertEqual(self.store.agent_pause()["paused_by"], (rejected,))
        await self.assert_paused()
        await self.restart()
        self.assertEqual(self.store.agent_pause()["paused_by"], (rejected,))

    async def test_a_reject_whose_pause_write_fails_still_stops_the_agents_held_action(self) -> None:
        rejected = await self.asked(DELETE)
        own, go, action = await self.agent_claimed_and_waiting()
        with patch.object(self.store.file_store, "write_agent_pause", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                await self.manager.reject(rejected, comment="no")
        go.set()
        with self.assertRaises(BrowserActionError) as refused:
            await asyncio.wait_for(action, WAIT_SECONDS)

        self.assertEqual(refused.exception.code, SUSPENDED)
        self.assertEqual((self.page.clicks, await self.status(own)), (0, "approved"))

    async def test_a_reject_whose_pause_write_fails_has_dropped_the_held_text(self) -> None:
        typed = BrowserActionDecision(
            action="type", reason="card", selector="#card", text="4111", sensitive=True, risk_category="payment"
        )
        asked = await self.asked(typed)
        self.assertIn(asked, self.store._sensitive_texts)
        with patch.object(self.store.file_store, "write_agent_pause", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                await self.manager.reject(asked, comment="no")

        self.assertEqual(await self.status(asked), "pending")
        self.assertNotIn(asked, self.store._sensitive_texts)

    async def test_an_approve_leaves_an_unreadable_pause_file_and_the_pause(self) -> None:
        self.pause_file.write_text("pause", encoding="utf-8")
        with self.assertLogs("app.approvals", level="ERROR"):
            await self.restart()
        rejected = await self.asked(DELETE)
        await self.manager.reject(rejected, comment="no")
        await self.manager.approve(rejected, comment="yes after all")

        self.assertEqual(self.pause_file.read_text(encoding="utf-8"), "pause")
        await self.assert_paused()


class StepReportTests(PauseBase):
    async def _step(self, approval_id: str):
        # The step's observation needs a real page; only the action it decides runs on the fake one.
        self.manager.observe = AsyncMock(return_value={"url": self.page.url})  # type: ignore[method-assign]
        orchestrator = BrowserOrchestrator(self.manager, SimpleNamespace(get=lambda _name: DecidingAdapter(PAY)))
        return await orchestrator.step(session_id=SESSION, provider_name="openai", goal="pay", approval_id=approval_id)

    def assert_reported_as_suspended(self, step: Any) -> None:
        self.assertEqual(step.status, "error")
        self.assertEqual((step.execution or {}).get("code"), SUSPENDED, step.error)
        self.assertIn("was approved by the agent", step.error)
        self.assertEqual(self.page.clicks, 0)

    async def test_a_step_refused_at_its_claim_says_its_approval_waits_for_an_operator(self) -> None:
        own = await self.asked(PAY)
        await self.agent_approves(own)
        await self.manager.reject(await self.asked(DELETE), comment="no")

        self.assert_reported_as_suspended(await self._step(own))

    async def test_a_step_stopped_before_its_effect_says_its_approval_waits_for_an_operator(self) -> None:
        rejected = await self.asked(DELETE)
        own = await self.asked(PAY)
        await self.agent_approves(own)
        reached, go = self.park_in_the_pipeline(own)
        step = asyncio.create_task(self._step(own))
        await asyncio.wait_for(reached.wait(), WAIT_SECONDS)
        await self.manager.reject(rejected, comment="no")
        go.set()

        self.assert_reported_as_suspended(await asyncio.wait_for(step, WAIT_SECONDS))


class LiftTests(PauseBase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.app = FastAPI(dependencies=[Depends(require_session_access)])
        self.app.state.browser_manager = self.manager
        self.app.include_router(create_operations_router(manager=self.manager, proxy_store=None, cron_service=None))

    async def request(self, method: str, path: str, operator: OperatorIdentity | None = None, **sent: Any):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            with acting_as(operator):
                return await client.request(method, path, **sent)

    async def lift(self, operator: OperatorIdentity | None = None) -> httpx.Response:
        return await self.request("POST", "/approvals/agent-pause/lift", operator, json={"comment": "go on"})

    async def shown(self, operator: OperatorIdentity | None = None) -> httpx.Response:
        return await self.request("GET", "/approvals/agent-pause", operator)

    async def lifted_events(self) -> list[dict[str, Any]]:
        return [event.details for event in await self.manager.audit.list(event_type="agent_pause_lifted")]

    async def test_an_admin_lifts_the_pause_and_nothing_is_approved_or_run(self) -> None:
        unspent = await self.asked(PAY)
        await self.agent_approves(unspent)
        rejected = await self.asked(DELETE)
        await self.manager.reject(rejected, comment="no")
        waiting = await self.asked(POST)
        with self.assertRaisesRegex(PermissionError, PAUSED):
            await self.agent_approves(waiting)
        self.assertEqual((await self.shown()).json()["paused_by"], [rejected])

        answer = await self.lift()

        self.assertEqual((answer.status_code, answer.json()["lifted"]), (200, [rejected]), answer.text)
        statuses = [await self.status(approval_id) for approval_id in (rejected, waiting, unspent)]
        self.assertEqual(statuses, ["rejected", "pending", "approved"])
        [event] = await self.lifted_events()
        self.assertEqual((event["approval_ids"], event["comment"]), ([rejected], "go on"))
        again = await self.lift()
        self.assertEqual((again.status_code, again.json()["lifted"]), (200, []), again.text)
        self.assertIn("nothing was lifted", again.json()["message"])
        self.assertEqual(len(await self.lifted_events()), 1)
        self.assertFalse((await self.shown()).json()["paused"])
        self.assertEqual((await self.agent_approves(waiting))["decided_via"], "agent")

    async def test_a_lift_is_refused_to_a_caller_api_admin_operators_does_not_list(self) -> None:
        self.settings.api_admin_operators = "alice"
        await self.manager.reject(await self.asked(DELETE), comment="no")

        for who, operator in (("bob, by a named credential", BOB), ("alice, by a header alone", ALICE_BY_HEADER)):
            with self.subTest(who=who):
                self.assertEqual((await self.lift(operator)).status_code, 403)
                self.assertEqual((await self.shown(operator)).status_code, 403)
        await self.assert_paused()
        self.assertEqual(await self.lifted_events(), [])

        self.assertEqual((await self.lift(ALICE)).status_code, 200)
        await self.assert_not_paused()

    async def test_lifting_the_pause_clears_a_held_actions_suspension(self) -> None:
        rejected = await self.asked(DELETE)
        own, go, action = await self.agent_claimed_and_waiting()
        await self.manager.reject(rejected, comment="no")

        self.assertEqual((await self.lift()).status_code, 200)
        go.set()
        await asyncio.wait_for(action, WAIT_SECONDS)

        self.assertEqual((self.page.clicks, await self.status(own)), (1, "executed"))

    async def test_a_lifted_reject_waiting_on_a_claim_does_not_pause_the_agent_once_given_back(self) -> None:
        _, held, go, action = await self.claimed_and_waiting()
        await self.manager.reject(held, comment="stop")  # it waits on the claim
        self.assertFalse(await agent_may_approve(self.store))

        self.assertEqual((await self.lift()).status_code, 200)
        go.set()
        with self.assertRaises(BrowserActionError):
            await asyncio.wait_for(action, WAIT_SECONDS)

        self.assertEqual((self.page.clicks, await self.status(held)), (0, "rejected"))
        await self.assert_not_paused()

    async def test_a_cancelled_lift_leaves_the_file_and_the_audit_event_agreeing(self) -> None:
        rejected = await self.asked(DELETE)
        await self.manager.reject(rejected, comment="no")
        writing, release = threading.Event(), threading.Event()
        write = self.store.file_store.write_agent_pause

        def held(pause: Any) -> None:
            writing.set()
            release.wait(WAIT_SECONDS)
            write(pause)

        self.store.file_store.write_agent_pause = held  # type: ignore[method-assign]
        lift = asyncio.create_task(self.manager.lift_agent_pause(comment="go on"))
        self.assertTrue(await asyncio.to_thread(writing.wait, WAIT_SECONDS))
        lift.cancel()
        await asyncio.sleep(0)  # the cancellation reaches the lift while its write is under way
        release.set()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(lift, WAIT_SECONDS)

        self.assertEqual([event["approval_ids"] for event in await self.lifted_events()], [[rejected]])
        self.assertEqual(json.loads(self.pause_file.read_text(encoding="utf-8"))["paused_by"], [])
        self.assertTrue(await agent_may_approve(self.store))

    async def test_a_lift_rewrites_an_unreadable_pause_file(self) -> None:
        self.pause_file.write_text("\x00 not json", encoding="utf-8")
        with self.assertLogs("app.approvals", level="ERROR"):
            await self.restart()
        self.assertFalse(await agent_may_approve(self.store))

        self.assertEqual((await self.lift()).status_code, 200)

        self.assertTrue(await agent_may_approve(self.store))
        await self.restart()
        self.assertTrue(await agent_may_approve(self.store))

    async def test_a_lift_requires_its_audit_write(self) -> None:
        rejected = await self.asked(DELETE)
        await self.manager.reject(rejected)
        original = self.pause_file.read_bytes()

        with patch.object(self.manager.audit, "append", side_effect=OSError("audit write failed")):
            with self.assertRaisesRegex(OSError, "audit write failed"):
                await self.manager.lift_agent_pause()

        self.assertTrue(self.store.agent_pause()["paused"])
        self.assertEqual(self.pause_file.read_bytes(), original)
        await self.restart()
        self.assertEqual(self.store.agent_pause()["paused_by"], (rejected,))

    async def test_a_lift_whose_pause_write_fails_raises_and_leaves_the_agent_paused(self) -> None:
        rejected = await self.asked(DELETE)
        await self.manager.reject(rejected, comment="no")

        with patch.object(self.store.file_store, "write_agent_pause", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                await self.manager.lift_agent_pause(comment="go on")

        self.assertEqual(self.store.agent_pause()["paused_by"], (rejected,))
        await self.assert_paused()
        await self.restart()
        self.assertEqual(self.store.agent_pause()["paused_by"], (rejected,))

    async def assert_lift_requires_manual_repair(self) -> None:
        with self.assertLogs("app.approvals", level="ERROR"):
            await self.restart()
        answer = await self.lift()
        self.assertEqual(answer.status_code, 500, answer.text)
        self.assertIn(str(self.pause_file), answer.json()["detail"])
        self.assertIn("repair it by hand", answer.json()["detail"])
        self.assertTrue(self.store.agent_pause()["paused"])
        self.assertEqual(await self.lifted_events(), [])

    async def test_lifting_a_pause_directory_requests_manual_repair(self) -> None:
        self.pause_file.mkdir()
        await self.assert_lift_requires_manual_repair()

    async def test_lifting_a_dangling_pause_link_requests_manual_repair(self) -> None:
        target = self.pause_file.with_name("pause-target")
        if os.name == "nt":
            import _winapi

            target.mkdir()
            _winapi.CreateJunction(str(target), str(self.pause_file))
            target.rename(target.with_name("moved-pause-target"))
        else:
            self.pause_file.symlink_to(target)
        await self.assert_lift_requires_manual_repair()

    async def test_rejecting_a_spent_self_approval_pauses_the_agent(self) -> None:
        approval_id = await self.asked(PAY)
        await self.agent_approves(approval_id)
        await self.manager.execute_decision(SESSION, PAY, approval_id=approval_id)

        answer = await self.request("POST", f"/approvals/{approval_id}/reject", json={"comment": "stop"})

        self.assertEqual(answer.status_code, 409, answer.text)
        self.assertIn("the agent is paused", answer.json()["detail"])
        self.assertEqual(await self.status(approval_id), "executed")
        await self.restart()
        self.assertEqual(self.store.agent_pause()["paused_by"], (approval_id,))

    async def test_the_agents_own_reject_of_its_spent_self_approval_does_not_pause_it(self) -> None:
        approval_id = await self.asked(PAY)
        await self.agent_approves(approval_id)
        await self.manager.execute_decision(SESSION, PAY, approval_id=approval_id)

        with self.assertRaisesRegex(ServerStateRefusal, "has already been spent"):
            await self.manager.reject(approval_id, comment="mine", decided_via="agent")

        self.assertEqual(await self.status(approval_id), "executed")
        await self.assert_not_paused()

    async def test_a_lift_ends_a_pause_whose_rejection_cannot_be_approved_again(self) -> None:
        typed = BrowserActionDecision(
            action="type", reason="card", selector="#card", text="4111", sensitive=True, risk_category="payment"
        )
        rejected = await self.asked(typed)
        await self.manager.reject(rejected, comment="no")  # the text is dropped with the reject
        with self.assertRaisesRegex(ServerStateRefusal, "text is no longer held"):
            await self.manager.approve(rejected, comment="yes after all")
        await self.assert_paused()

        self.assertEqual((await self.lift()).status_code, 200)

        await self.assert_not_paused()


def _unexpected_pause_references(path: str, source: str) -> list[tuple[str, str, str]]:
    """Check allowlisted spellings and scopes in the AST."""

    def scan(node: ast.AST, scope: str) -> Iterator[tuple[str, str, str]]:
        if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            owner = f"{scope}.{node.name}" if scope else node.name
            if node.name in PAUSE_REFERENCES and (path, owner) not in PAUSE_REFERENCES[node.name]:
                yield path, owner, node.name
            for statement in node.body:
                yield from scan(statement, owner)
            for child in ast.iter_child_nodes(node):
                if child not in node.body:
                    yield from scan(child, scope)
            return

        names: tuple[str, ...] = ()
        if isinstance(node, ast.Attribute):
            names = (node.attr,)
        elif isinstance(node, ast.Name):
            names = (node.id,)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            names = (node.value,)
        elif isinstance(node, ast.alias):
            names = (node.name.rsplit(".", 1)[-1], node.asname or "")
        elif isinstance(node, ast.Lambda):
            scope = f"{scope}.<lambda>"

        for name in names:
            if name in PAUSE_REFERENCES and (path, scope) not in PAUSE_REFERENCES[name]:
                yield path, scope, name
        for child in ast.iter_child_nodes(node):
            yield from scan(child, scope)

    return list(scan(ast.parse(source), ""))


class PauseReferencesFollowTheAllowlistTests(unittest.TestCase):
    def test_the_source_check_names_the_pause_writers(self) -> None:
        for path in ("tool_gateway/gateway.py", "approvals.py"):
            for name in PAUSE_REFERENCES:
                cases = {
                    "attribute": (f"def helper(store):\n    reference = store.{name}\n", "helper"),
                    "import alias": (
                        f"def helper():\n    from app import {name} as renamed\n    return renamed\n",
                        "helper",
                    ),
                    "string": (f"def helper(store):\n    return getattr(store, {name!r})\n", "helper"),
                    "lambda": (f"def helper(store):\n    return lambda: store.{name}\n", "helper.<lambda>"),
                    "name": (f"def helper():\n    return {name}\n", "helper"),
                    "definition": (f"def {name}():\n    pass\n", name),
                }
                for case, (source, scope) in cases.items():
                    with self.subTest(path=path, name=name, case=case):
                        self.assertEqual(_unexpected_pause_references(path, source), [(path, scope, name)])

    def test_the_source_check_names_a_lambda_inside_an_allowed_scope(self) -> None:
        source = "class ApprovalStore:\n    def decide(self):\n        return lambda: self._pause_for\n"
        self.assertEqual(
            _unexpected_pause_references("approvals.py", source),
            [("approvals.py", "ApprovalStore.decide.<lambda>", "_pause_for")],
        )

    def test_pause_references_follow_the_allowlist(self) -> None:
        app_root = Path(__file__).resolve().parent.parent / "app"
        unexpected = [
            reference
            for path in app_root.rglob("*.py")
            for reference in _unexpected_pause_references(
                path.relative_to(app_root).as_posix(), path.read_text(encoding="utf-8")
            )
        ]
        self.assertEqual(unexpected, [])


if __name__ == "__main__":
    unittest.main()
