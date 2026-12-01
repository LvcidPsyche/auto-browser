from __future__ import annotations

import asyncio
import functools
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from playwright.async_api import Error as PlaywrightError

from .approvals import SENSITIVE_TEXT_PREFIX, ApprovalRequiredError, given_back_notes, held_for_execution
from .browser_manager import BrowserManager
from .models import (
    AgentRunResult,
    AgentStepResult,
    BrowserActionDecision,
    ProviderName,
    ResumeCheckpoint,
    WorkflowProfile,
)
from .provider_registry import ProviderRegistry
from .providers.base import ProviderAPIError, ProviderDecision
from .utils import error_lines_for_log, error_text, error_text_for_log

logger = logging.getLogger(__name__)

# How long to let a navigating page settle before observing it again.
OBSERVE_RETRY_DELAY_SECONDS = 0.5
# The decision comment on an approval the agent gave itself.
AUTONOMOUS_APPROVAL_COMMENT = "Approved by the agent (AUTONOMOUS_APPROVALS=true)"
# What a failed step's error says, whatever went wrong: the provider's status, its text and a path in an OS error stay
# in the log (the step's ERROR line), and reach neither the caller nor a job's record.
PROVIDER_FAILED_ERROR = "Provider request failed"
STEP_FAILED_ERROR = "Agent step failed"
# What a provider's failure is answered with: its status is the provider's, so it is fixed here.
PROVIDER_RETRYABLE_STATUS = 503
PROVIDER_REFUSED_STATUS = 502


def _provider_failure_status(exc: Exception) -> int | None:
    """503 where trying again may help and 502 where it will not, for a failure on the provider's side; None for any
    other failure. Never the status the provider answered with."""
    if isinstance(exc, ProviderAPIError):
        return PROVIDER_RETRYABLE_STATUS if exc.retryable else PROVIDER_REFUSED_STATUS
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return PROVIDER_RETRYABLE_STATUS if status == 429 or status >= 500 else PROVIDER_REFUSED_STATUS
    return None


_REDACTED = "[REDACTED]"


def _execution_hides_step_text(decision: BrowserActionDecision, execution: dict[str, Any] | None) -> bool:
    if not isinstance(execution, dict):
        return False
    if execution.get("text_redacted") is True:
        return True
    target = execution.get("target")
    if isinstance(target, dict) and target.get("text_redacted") is True:
        return True
    approval = execution.get("approval")
    if decision.action == "type" and isinstance(approval, dict):
        field_read = approval.get("field_read")
        if field_read in ("secret", "unread"):
            return True
        action = approval.get("action")
        if isinstance(action, dict):
            stored_text = action.get("text")
            if isinstance(stored_text, str) and stored_text.startswith(SENSITIVE_TEXT_PREFIX):
                return True
    return False


def _redacted_step_output(
    decision: BrowserActionDecision,
    execution: dict[str, Any] | None,
    raw_text: str | None,
    *,
    force_redact: bool = False,
) -> tuple[dict[str, Any], str | None]:
    """Redact typed secret text in `decision` (and any verbatim echo in `decision["reason"]`) and drop `raw_text`
    before building `AgentStepResult`.

    Triggered consistently with approval storage (3-2): whenever `force_redact` is True (e.g., autonomous retry
    of a secret/unread approval), `decision.sensitive` is True, the execution redacted the typed text, or a `type`
    approval read the field as non-plain (`secret`/`unread`).
    """
    decision_dict = decision.model_dump()
    if force_redact or decision.sensitive or _execution_hides_step_text(decision, execution):
        secret_text = decision_dict.get("text")
        if isinstance(secret_text, str) and secret_text:
            decision_dict["text"] = _REDACTED
            if len(secret_text) >= 4 and isinstance(decision_dict.get("reason"), str):
                decision_dict["reason"] = decision_dict["reason"].replace(secret_text, _REDACTED)
        return decision_dict, None
    return decision_dict, raw_text


class BrowserOrchestrator:
    def __init__(self, manager: BrowserManager, registry: ProviderRegistry):
        self.manager = manager
        self.registry = registry

    def list_providers(self):
        return self.registry.list()

    async def step(
        self,
        *,
        session_id: str,
        provider_name: ProviderName,
        goal: str,
        observation_limit: int = 40,
        context_hints: str | None = None,
        approval_id: str | None = None,
        provider_model: str | None = None,
        workflow_profile: WorkflowProfile = "fast",
        previous_steps: list[AgentStepResult] | None = None,
        resume_checkpoints: list[ResumeCheckpoint] | None = None,
    ) -> AgentStepResult:
        workflow_profile = self._effective_profile(workflow_profile)
        adapter = self.registry.get(provider_name)
        model_name = provider_model or adapter.default_model
        session = await self.manager.get_session(session_id)
        memory_context = getattr(session, "metadata", {}).get("memory_context")
        effective_goal = f"{memory_context}\n\n---\nCurrent goal: {goal}" if memory_context else goal
        effective_context_hints = self._context_hints_for_profile(context_hints, workflow_profile)
        try:
            observation = await self._observe(session_id, observation_limit)
        except PlaywrightError as exc:
            # A page still navigating from the last step's click (or crashed)
            # made observe raise, which escaped run(): /agent/run returned a
            # 500 and every completed step was lost with it.
            logger.warning("agent step could not observe session %s: %s", session_id, error_text_for_log(exc))
            result = AgentStepResult(
                provider=provider_name,
                model=model_name,
                goal=goal,
                workflow_profile=workflow_profile,
                status="error",
                observation={},
                decision={},
                execution=None,
                usage=None,
                raw_text=None,
                error=f"Could not observe the page: {error_text(exc)}"[:300],
                error_code=None,
            )
            await self._append_agent_log(session_id, "agent_steps.jsonl", result.model_dump())
            return result
        prompt_history = self._summarize_previous_steps(previous_steps or [])

        try:
            provider_decision = await adapter.decide(
                goal=effective_goal,
                observation=observation,
                context_hints=effective_context_hints,
                previous_steps=prompt_history,
                model_override=provider_model,
                resume_checkpoints=resume_checkpoints,
            )
            execute = functools.partial(
                self._execute_decision,
                session_id=session_id,
                goal=goal,
                observation=observation,
                provider_decision=provider_decision,
                workflow_profile=workflow_profile,
            )
            try:
                result = await execute(approval_id=approval_id)
            except ApprovalRequiredError as exc:
                if not self.manager.settings.autonomous_approvals:
                    raise
                # The agent approves its own action and carries on. The
                # approval is still created, decided and executed, so the audit
                # log and witness chain show what ran on the agent's say-so.
                try:
                    await self.manager.approve(
                        exc.approval.id, comment=AUTONOMOUS_APPROVAL_COMMENT, decided_via="agent"
                    )
                except PermissionError:
                    # An operator turned this action down, or decided this
                    # approval already: it waits for them.
                    raise exc from None
                logger.info(
                    "agent approved its own %s action %s in session %s (AUTONOMOUS_APPROVALS)",
                    exc.approval.kind,
                    exc.approval.id,
                    session_id,
                )
                approval_was_secret = provider_decision.decision.action == "type" and (
                    exc.approval.field_read != "plain"
                    or bool(exc.approval.action.text and exc.approval.action.text.startswith(SENSITIVE_TEXT_PREFIX))
                )
                result = await execute(approval_id=exc.approval.id, force_redact=approval_was_secret)
        except ApprovalRequiredError as exc:
            decision_dict, raw_text = _redacted_step_output(
                provider_decision.decision,
                exc.payload,
                provider_decision.raw_text,
            )
            result = AgentStepResult(
                provider=provider_name,
                model=model_name,
                goal=goal,
                workflow_profile=workflow_profile,
                status="approval_required",
                observation=observation,
                decision=decision_dict,
                execution=exc.payload,
                usage=provider_decision.usage,
                raw_text=raw_text,
                error=None,
                error_code=None,
            )
        except Exception as exc:
            # This module logged nothing at all, so a crashing provider adapter,
            # a Playwright error and a JSON parse failure were indistinguishable
            # — the caller got the constant string "Agent step failed" and there
            # was no server-side traceback anywhere to diagnose from. Its frames, and not by exc_info, which prints
            # the error's text as it is: a page's, in a Playwright error, or a provider's answer.
            logger.error(
                "agent step failed for session %s (provider=%s): %s: %s\n%s",
                session_id,
                provider_name,
                type(exc).__name__,
                error_text_for_log(exc),
                error_lines_for_log(exc),
            )
            error_code = _provider_failure_status(exc)
            error_message = PROVIDER_FAILED_ERROR if error_code else STEP_FAILED_ERROR
            result = AgentStepResult(
                provider=provider_name,
                model=model_name,
                goal=goal,
                workflow_profile=workflow_profile,
                status="error",
                observation=observation,
                decision={},
                # A refusal before the effect gave the step's approvals back: say so,
                # or the caller asks again and queues a second approval for the action.
                execution=given_back_notes(exc) or None,
                usage=None,
                raw_text=None,
                error=error_message,
                error_code=error_code,
            )

        await self._append_agent_log(session_id, "agent_steps.jsonl", result.model_dump())
        return result

    async def run(
        self,
        *,
        session_id: str,
        provider_name: ProviderName,
        goal: str,
        max_steps: int,
        observation_limit: int = 40,
        context_hints: str | None = None,
        approval_id: str | None = None,
        provider_model: str | None = None,
        workflow_profile: WorkflowProfile = "fast",
        on_step: Callable[[int, AgentStepResult], Awaitable[None]] | None = None,
        resume_checkpoints: list[ResumeCheckpoint] | None = None,
    ) -> AgentRunResult:
        workflow_profile = self._effective_profile(workflow_profile)
        steps: list[AgentStepResult] = []
        final_status = "max_steps_reached"
        adapter = self.registry.get(provider_name)
        model_name = provider_model or adapter.default_model

        for index in range(max_steps):
            step_result = await self.step(
                session_id=session_id,
                provider_name=provider_name,
                goal=goal,
                observation_limit=observation_limit,
                context_hints=context_hints,
                approval_id=approval_id,
                provider_model=provider_model,
                workflow_profile=workflow_profile,
                previous_steps=steps,
                resume_checkpoints=resume_checkpoints,
            )
            steps.append(step_result)
            if on_step is not None:
                await on_step(index + 1, step_result)
            model_name = step_result.model
            if self._should_trigger_loop_takeover(steps):
                takeover_reason = "Agent loop guard triggered after repeated low-progress actions"
                execution = await self.manager.request_human_takeover(session_id, reason=takeover_reason)
                steps.append(
                    AgentStepResult(
                        provider=provider_name,
                        model=model_name,
                        goal=goal,
                        workflow_profile=workflow_profile,
                        status="takeover",
                        observation=step_result.observation,
                        decision={
                            "action": "request_human_takeover",
                            "reason": takeover_reason,
                            "risk_category": "write",
                        },
                        execution=execution,
                        usage=None,
                        raw_text=None,
                        error=None,
                        error_code=None,
                    )
                )
                final_status = "takeover"
                break
            if step_result.status in {"done", "takeover", "approval_required", "error"}:
                final_status = step_result.status
                break
            if index == max_steps - 1:
                final_status = "max_steps_reached"
        final_session = await self.manager.get_session_summary(session_id)
        payload = AgentRunResult(
            provider=provider_name,
            model=model_name,
            goal=goal,
            workflow_profile=workflow_profile,
            status=final_status,
            steps=steps,
            final_session=final_session,
        )
        await self._append_agent_log(session_id, "agent_runs.jsonl", payload.model_dump())
        return payload

    def _effective_profile(self, workflow_profile: WorkflowProfile) -> WorkflowProfile:
        """``governed`` whatever the request says, when FORCE_GOVERNED_APPROVALS is on.

        The profile comes from the request: a caller of the REST /agent routes,
        the MCP queue tools or a cron job picks it, and it defaults to fast. A
        server that opted in to forced approvals decides instead, so the step's
        hints, its approvals and its result all see governed.
        """
        return "governed" if self.manager.settings.force_governed_approvals else workflow_profile

    async def _observe(self, session_id: str, limit: int) -> dict[str, Any]:
        try:
            return await self.manager.observe(session_id, limit=limit)
        except PlaywrightError:
            await asyncio.sleep(OBSERVE_RETRY_DELAY_SECONDS)
            return await self.manager.observe(session_id, limit=limit)

    async def _execute_decision(
        self,
        *,
        session_id: str,
        goal: str,
        observation: dict[str, Any],
        provider_decision: ProviderDecision,
        approval_id: str | None,
        workflow_profile: WorkflowProfile,
        force_redact: bool = False,
    ) -> AgentStepResult:
        decision = provider_decision.decision
        execution: dict[str, Any] | None = None
        status: str

        if decision.action == "done":
            status = "done"
        elif decision.action == "request_human_takeover":
            execution = await self.manager.request_human_takeover(session_id, reason=decision.reason)
            status = "takeover"
        elif decision.action in {
            "navigate",
            "click",
            "hover",
            "select_option",
            "type",
            "press",
            "scroll",
            "wait",
            "reload",
            "go_back",
            "go_forward",
            "upload",
        }:
            approval = None
            if workflow_profile == "governed":
                if decision.action == "upload":
                    # The file first, as execute_decision does: not asked for, nor claimed, for a missing file.
                    session = await self.manager.get_session(session_id)
                    await self.manager.uploads.safe_path(decision.file_path or "", session=session)
                approval = await self.manager.require_governed_approval(
                    session_id,
                    decision,
                    approval_id=approval_id,
                )
            if approval is None:
                execution = await self.manager.execute_decision(session_id, decision, approval_id=approval_id)
            else:
                # The governed approval is consumed here: for a write the
                # runtime does not itself require approval for, nothing below
                # this would, and the same approval ran the action every step.
                async with held_for_execution(self.manager.approvals, approval.id, may_give_back=True):
                    execution = await self.manager.execute_decision(session_id, decision, approval_id=approval_id)
            status = "acted"
        else:  # pragma: no cover - guarded by schema
            raise ValueError(f"Unsupported action: {decision.action}")

        decision_dict, raw_text = _redacted_step_output(
            decision, execution, provider_decision.raw_text, force_redact=force_redact
        )
        return AgentStepResult(
            provider=provider_decision.provider,
            model=provider_decision.model,
            goal=goal,
            workflow_profile=workflow_profile,
            status=status,  # type: ignore[arg-type]
            observation=observation,
            decision=decision_dict,
            execution=execution,
            usage=provider_decision.usage,
            raw_text=raw_text,
            error=None,
            error_code=None,
        )

    @staticmethod
    def _context_hints_for_profile(context_hints: str | None, workflow_profile: WorkflowProfile) -> str | None:
        if workflow_profile == "fast":
            return context_hints
        governed_hint = (
            "Workflow profile: governed. Prefer inspect/read actions before mutating state. "
            "Use normal write actions only when the target is unambiguous and confidence is high. "
            "For login, MFA, posting, payment, account changes, destructive actions, sensitive data, "
            "or uncertainty, request human takeover instead of proceeding."
        )
        if context_hints:
            return f"{context_hints}\n\n{governed_hint}"
        return governed_hint

    @staticmethod
    def _summarize_previous_steps(steps: list[AgentStepResult]) -> list[dict[str, Any]]:
        summary: list[dict[str, Any]] = []
        for item in steps[-6:]:
            execution = item.execution or {}
            after = execution.get("after") if isinstance(execution, dict) else None
            summary.append(
                {
                    "status": item.status,
                    "action": item.decision.get("action"),
                    "reason": item.decision.get("reason"),
                    "url": (after or {}).get("url") or item.observation.get("url"),
                    "title": (after or {}).get("title") or item.observation.get("title"),
                    "error": item.error,
                }
            )
        return summary

    @classmethod
    def _should_trigger_loop_takeover(cls, steps: list[AgentStepResult]) -> bool:
        window = steps[-3:]
        if len(window) < 3:
            return False
        if any(step.status != "acted" for step in window):
            return False
        if any(not cls._is_low_progress_step(step) for step in window):
            return False
        signatures = {cls._action_signature(step) for step in window}
        return len(signatures) == 1

    @staticmethod
    def _action_signature(step: AgentStepResult) -> tuple[Any, ...]:
        decision = step.decision or {}
        return (
            decision.get("action"),
            decision.get("element_id"),
            decision.get("selector"),
            decision.get("url"),
            decision.get("text"),
            decision.get("key"),
            decision.get("delta_x"),
            decision.get("delta_y"),
            decision.get("wait_ms"),
        )

    @staticmethod
    def _is_low_progress_step(step: AgentStepResult) -> bool:
        execution = step.execution if isinstance(step.execution, dict) else {}
        verification = execution.get("verification") if isinstance(execution, dict) else {}
        if isinstance(verification, dict) and verification.get("verified") is False:
            return True

        before = execution.get("before") if isinstance(execution, dict) else {}
        after = execution.get("after") if isinstance(execution, dict) else {}
        if not isinstance(before, dict) or not isinstance(after, dict):
            return False
        return (
            before.get("url") == after.get("url")
            and before.get("title") == after.get("title")
            and before.get("text_excerpt") == after.get("text_excerpt")
        )

    async def _append_agent_log(self, session_id: str, filename: str, payload: dict[str, Any]) -> None:
        session = await self.manager.get_session(session_id)
        await self.manager._append_jsonl(session.artifact_dir / filename, payload)
