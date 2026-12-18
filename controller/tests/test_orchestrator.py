from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from playwright.async_api import Error as PlaywrightError

from app.approval_execution import ApprovalRefusal
from app.approvals import APPROVAL_SUSPENDED, ApprovalRequiredError
from app.browser.click_target import TargetClassificationFailed
from app.models import ApprovalRecord, BrowserActionDecision, ResumeCheckpoint
from app.orchestrator import BrowserOrchestrator
from app.providers.base import ProviderAPIError, ProviderDecision


class RepeatingAdapter:
    default_model = "test-model"

    async def decide(self, **kwargs):
        return ProviderDecision(
            provider="openai",
            model="test-model",
            decision=BrowserActionDecision(
                action="click",
                reason="Click the same thing again",
                element_id="op-repeat",
                risk_category="write",
            ),
            usage={"provider": "fake"},
            raw_text='{"action":"click"}',
        )


class StaticRegistry:
    def __init__(self, adapter) -> None:
        self.adapter = adapter

    def get(self, name):
        return self.adapter

    def list(self):
        return []


class BrowserOrchestratorLoopGuardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        artifact_dir = Path(self.tempdir.name)
        self.session = SimpleNamespace(artifact_dir=artifact_dir)
        self.manager = SimpleNamespace(
            settings=SimpleNamespace(autonomous_approvals=False, force_governed_approvals=False),
            observe=AsyncMock(
                return_value={
                    "url": "https://example.com",
                    "title": "Example",
                    "text_excerpt": "same page",
                    "screenshot_path": str(artifact_dir / "screen.png"),
                }
            ),
            execute_decision=AsyncMock(
                return_value={
                    "before": {"url": "https://example.com", "title": "Example", "text_excerpt": "same page"},
                    "after": {"url": "https://example.com", "title": "Example", "text_excerpt": "same page"},
                    "verification": {"verified": False, "signals": []},
                }
            ),
            require_governed_approval=AsyncMock(return_value=None),
            request_human_takeover=AsyncMock(return_value={"takeover_url": "http://127.0.0.1:6080/vnc.html"}),
            get_session=AsyncMock(return_value=self.session),
            get_session_summary=AsyncMock(return_value={"id": "session-1", "status": "active"}),
            _append_jsonl=AsyncMock(),
            _session_summary=AsyncMock(return_value={"id": "session-1", "status": "active"}),
        )
        self.orchestrator = BrowserOrchestrator(self.manager, StaticRegistry(RepeatingAdapter()))

    async def asyncTearDown(self) -> None:
        self.tempdir.cleanup()

    async def test_run_triggers_takeover_after_repeated_low_progress_steps(self) -> None:
        result = await self.orchestrator.run(
            session_id="session-1",
            provider_name="openai",
            goal="Keep clicking until something happens",
            max_steps=6,
        )

        self.assertEqual(result.status, "takeover")
        self.assertEqual(result.steps[-1].status, "takeover")
        self.assertEqual(result.steps[-1].decision["action"], "request_human_takeover")
        self.manager.request_human_takeover.assert_awaited_once()
        self.assertEqual(self.manager.execute_decision.await_count, 3)

    async def test_observe_retries_once_while_the_page_navigates(self) -> None:
        observation = await self.manager.observe("session-1")
        self.manager.observe = AsyncMock(
            side_effect=[PlaywrightError("Execution context was destroyed"), observation, observation]
        )

        with patch("app.orchestrator.OBSERVE_RETRY_DELAY_SECONDS", 0):
            result = await self.orchestrator.step(session_id="session-1", provider_name="openai", goal="Click")

        self.assertEqual(result.status, "acted")
        self.assertEqual(result.observation["url"], "https://example.com")

    async def test_run_keeps_its_steps_when_the_page_cannot_be_observed(self) -> None:
        """observe raising escaped run(): /agent/run returned a 500 and the
        steps already taken were lost."""
        observation = await self.manager.observe("session-1")
        self.manager.observe = AsyncMock(
            side_effect=[observation, PlaywrightError("Target crashed"), PlaywrightError("Target crashed")]
        )

        with patch("app.orchestrator.OBSERVE_RETRY_DELAY_SECONDS", 0):
            result = await self.orchestrator.run(
                session_id="session-1", provider_name="openai", goal="Click", max_steps=5
            )

        self.assertEqual(result.status, "error")
        self.assertEqual([step.status for step in result.steps], ["acted", "error"])
        self.assertIn("Target crashed", result.steps[-1].error)

    async def test_step_prefixes_goal_with_memory_context(self) -> None:
        class MemoryAwareAdapter:
            default_model = "test-model"

            def __init__(self) -> None:
                self.last_goal = ""

            async def decide(self, **kwargs):
                self.last_goal = kwargs["goal"]
                return ProviderDecision(
                    provider="openai",
                    model="test-model",
                    decision=BrowserActionDecision(
                        action="done",
                        reason="Enough context",
                        risk_category="read",
                    ),
                    usage={"provider": "fake"},
                    raw_text='{"action":"done"}',
                )

        adapter = MemoryAwareAdapter()
        self.session.metadata = {"memory_context": "[Memory: checkout]\nKnown selector: #buy"}
        orchestrator = BrowserOrchestrator(self.manager, StaticRegistry(adapter))

        result = await orchestrator.step(
            session_id="session-1",
            provider_name="openai",
            goal="Click the buy button",
        )

        self.assertEqual(result.status, "done")
        self.assertIn("[Memory: checkout]", adapter.last_goal)
        self.assertIn("Current goal: Click the buy button", adapter.last_goal)

    async def test_governed_workflow_profile_adds_conservative_context(self) -> None:
        class ContextAwareAdapter:
            default_model = "test-model"

            def __init__(self) -> None:
                self.last_context_hints = ""

            async def decide(self, **kwargs):
                self.last_context_hints = kwargs["context_hints"]
                return ProviderDecision(
                    provider="openai",
                    model="test-model",
                    decision=BrowserActionDecision(
                        action="done",
                        reason="Enough context",
                        risk_category="read",
                    ),
                    usage={"provider": "fake"},
                    raw_text='{"action":"done"}',
                )

        adapter = ContextAwareAdapter()
        orchestrator = BrowserOrchestrator(self.manager, StaticRegistry(adapter))

        result = await orchestrator.step(
            session_id="session-1",
            provider_name="openai",
            goal="Inspect the account page",
            context_hints="Stay on the current account.",
            workflow_profile="governed",
        )

        self.assertEqual(result.workflow_profile, "governed")
        self.assertIn("Stay on the current account.", adapter.last_context_hints)
        self.assertIn("Workflow profile: governed", adapter.last_context_hints)
        self.assertIn("request human takeover", adapter.last_context_hints)

    async def test_run_hands_the_resume_checkpoints_to_the_planner_at_every_step(self) -> None:
        # STORE-24: they are the planner's data, beside the operator's hints and never merged into them.
        seen: list[dict] = []

        class RecordingAdapter(RepeatingAdapter):
            async def decide(self, **kwargs):
                seen.append(kwargs)
                return await super().decide(**kwargs)

        checkpoints = [ResumeCheckpoint(step_index=1, status="acted", url="https://x.test/")]
        orchestrator = BrowserOrchestrator(self.manager, StaticRegistry(RecordingAdapter()))

        await orchestrator.run(
            session_id="session-1",
            provider_name="openai",
            goal="Keep going",
            max_steps=2,
            context_hints="Stay on the account.",
            resume_checkpoints=checkpoints,
        )

        self.assertEqual(len(seen), 2)
        for kwargs in seen:
            self.assertEqual(kwargs["resume_checkpoints"], checkpoints)
            self.assertEqual(kwargs["context_hints"], "Stay on the account.")

    async def test_a_step_with_no_resume_checkpoints_passes_none(self) -> None:
        seen: list[dict] = []

        class RecordingAdapter(RepeatingAdapter):
            async def decide(self, **kwargs):
                seen.append(kwargs)
                return await super().decide(**kwargs)

        orchestrator = BrowserOrchestrator(self.manager, StaticRegistry(RecordingAdapter()))

        await orchestrator.step(session_id="session-1", provider_name="openai", goal="Click")

        self.assertIsNone(seen[0]["resume_checkpoints"])

    async def _step_failing_with(self, exc: Exception):
        class FailingAdapter:
            default_model = "test-model"

            async def decide(self, **kwargs):
                raise exc

        orchestrator = BrowserOrchestrator(self.manager, StaticRegistry(FailingAdapter()))
        return await orchestrator.step(session_id="session-1", provider_name="openai", goal="Click")

    async def test_a_providers_status_is_answered_as_a_fixed_502_or_503_and_never_the_upstreams(self) -> None:
        # STORE-27: a 401 or a 404 from the provider reached the caller as the step's own status.
        request = httpx.Request("POST", "https://api.example/v1")

        def upstream(status: int) -> httpx.HTTPStatusError:
            return httpx.HTTPStatusError("x", request=request, response=httpx.Response(status, request=request))

        def refusal(status: int | None, *, retryable: bool = False) -> ProviderAPIError:
            return ProviderAPIError(provider="openai", message="no", status_code=status, retryable=retryable)

        cases = [
            (refusal(401), 502),
            (refusal(404), 502),
            (refusal(400), 502),
            (refusal(429, retryable=True), 503),
            (refusal(500, retryable=True), 503),
            (refusal(503, retryable=True), 503),
            (refusal(None, retryable=True), 503),
            (refusal(None), 502),
            (upstream(401), 502),
            (upstream(404), 502),
            (upstream(429), 503),
            (upstream(500), 503),
            (upstream(503), 503),
        ]
        for exc, expected in cases:
            with self.subTest(exc=repr(exc)), self.assertLogs("app.orchestrator", level="ERROR"):
                result = await self._step_failing_with(exc)
                self.assertEqual(result.status, "error")
                self.assertEqual(result.error_code, expected)
                self.assertEqual(result.error, "Provider request failed")

    async def test_any_other_failure_says_agent_step_failed_and_names_no_path(self) -> None:
        # STORE-27: its class and text went into the 300-character message, a PermissionError's path with them.
        path = "/data/cli-home/tmp8x2k1"
        for exc in (
            RuntimeError(f"cannot use {path}"),
            PermissionError(13, "Permission denied", path),
            OSError(28, "No space left on device", path),
            ValueError(path),
        ):
            with self.subTest(exc=type(exc).__name__), self.assertLogs("app.orchestrator", level="ERROR") as logged:
                result = await self._step_failing_with(exc)
                self.assertEqual((result.status, result.error_code, result.error), ("error", None, "Agent step failed"))
                self.assertNotIn(path, result.model_dump_json())
                # The detail is kept for the operator, in the log.
                written = logged.records[0].getMessage()
                self.assertIn(type(exc).__name__, written)
                self.assertIn(path, written)

    async def _step_failing_at_the_action(self, exc: Exception):
        self.manager.execute_decision = AsyncMock(side_effect=exc)
        orchestrator = BrowserOrchestrator(self.manager, StaticRegistry(RepeatingAdapter()))
        with self.assertLogs("app.orchestrator", level="ERROR"):
            result = await orchestrator.step(session_id="session-1", provider_name="openai", goal="Click")
        self.manager.execute_decision.assert_awaited_once()
        return result

    async def test_a_step_whose_target_could_not_be_classified_answers_409_and_the_refusals_message(self) -> None:
        result = await self._step_failing_at_the_action(TargetClassificationFailed("click"))

        self.assertEqual(
            (result.status, result.error_code, result.error, result.execution),
            ("error", 409, "Could not classify the page target. Observe the page again and retry.", None),
        )

    async def test_a_step_whose_self_approval_is_suspended_answers_the_refusals_text_and_code(self) -> None:
        refused = ApprovalRefusal("approval abc waits for an operator", code=APPROVAL_SUSPENDED)

        result = await self._step_failing_at_the_action(refused)

        self.assertEqual(
            (result.status, result.error_code, result.error, result.execution),
            ("error", None, "approval abc waits for an operator", {"code": APPROVAL_SUSPENDED}),
        )

    async def test_any_other_failure_at_the_action_answers_the_fixed_error_and_no_execution(self) -> None:
        result = await self._step_failing_at_the_action(RuntimeError("boom"))

        self.assertEqual(
            (result.status, result.error_code, result.error, result.execution),
            ("error", None, "Agent step failed", None),
        )

    async def test_governed_workflow_profile_blocks_write_without_approval(self) -> None:
        approval = ApprovalRecord(
            id="approval-governed-1",
            session_id="session-1",
            kind="write",
            status="pending",
            created_at="2026-05-06T00:00:00Z",
            updated_at="2026-05-06T00:00:00Z",
            reason="Governed workflow requires operator approval.",
            action=BrowserActionDecision(
                action="click",
                reason="Click the account update button",
                element_id="op-save",
                risk_category="write",
            ),
        )
        self.manager.require_governed_approval = AsyncMock(side_effect=ApprovalRequiredError(approval))
        orchestrator = BrowserOrchestrator(self.manager, StaticRegistry(RepeatingAdapter()))

        result = await orchestrator.step(
            session_id="session-1",
            provider_name="openai",
            goal="Update the account page",
            workflow_profile="governed",
        )

        self.assertEqual(result.status, "approval_required")
        self.assertEqual(result.execution["approval"]["kind"], "write")
        self.manager.require_governed_approval.assert_awaited_once()
        self.manager.execute_decision.assert_not_awaited()

    async def test_fast_workflow_profile_executes_write_without_governed_gate(self) -> None:
        orchestrator = BrowserOrchestrator(self.manager, StaticRegistry(RepeatingAdapter()))

        result = await orchestrator.step(
            session_id="session-1",
            provider_name="openai",
            goal="Click the button",
            workflow_profile="fast",
        )

        self.assertEqual(result.status, "acted")
        self.manager.require_governed_approval.assert_not_awaited()
        self.manager.execute_decision.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
