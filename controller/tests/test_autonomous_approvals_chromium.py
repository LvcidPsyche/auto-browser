"""Under AUTONOMOUS_APPROVALS, an operator's rejection of Pay keeps the Chromium page unpaid."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.approvals import ApprovalRequiredError
from app.models import BrowserActionDecision, McpToolCallRequest
from app.orchestrator import BrowserOrchestrator
from app.session_ownership import acting_as
from app.tool_gateway.gateway import McpToolGateway
from tests._chromium import requires_chromium
from tests.test_allowed_hosts_navigation import (  # noqa: F401 - _shared_chromium: that module's autouse browser
    _shared_chromium,
    browser_env,
)
from tests.test_autonomous_approvals import ALICE, DecidingAdapter

pytestmark = [requires_chromium, pytest.mark.asyncio(loop_scope="module")]

SHOP = (
    "<title>shop</title>"
    "<button id='pay' onclick=\"document.getElementById('status').textContent = 'paid'\">Pay</button>"
    "<p id='status'>unpaid</p>"
)
# What the operator rejected, and the agent's retries of it.
REJECTED = BrowserActionDecision(action="click", reason="pay", selector="#pay")
RETRIES = {
    "another locator": BrowserActionDecision(action="click", reason="pay now", selector="button#pay"),
    "a type at the button": BrowserActionDecision(action="type", reason="pay", selector="#pay", text="1"),
}


@pytest.mark.parametrize("retry", list(RETRIES))
async def test_after_a_rejection_the_agents_retry_leaves_the_page_unpaid(tmp_path: Path, retry: str) -> None:
    async with browser_env(tmp_path, {"/shop": SHOP}) as env:
        env.manager.settings.autonomous_approvals = True
        session_id = await env.create("/shop")
        with pytest.raises(ApprovalRequiredError) as asked:
            await env.manager.execute_decision(session_id, REJECTED)
        assert asked.value.approval.kind == "payment"
        await env.manager.reject(asked.value.approval.id, comment="no")
        adapter = DecidingAdapter(RETRIES[retry])
        orchestrator = BrowserOrchestrator(env.manager, SimpleNamespace(get=lambda _name: adapter))

        step = await orchestrator.step(
            session_id=session_id, provider_name="openai", goal="buy the thing", workflow_profile="fast"
        )

        assert await env.manager.sessions[session_id].page.text_content("#status") == "unpaid"
        assert step.status == "approval_required", step.error
        assert (await env.manager.approvals.get(step.execution["approval_id"])).status == "pending"


async def test_a_fork_and_a_new_session_of_the_same_owner_wait_for_an_operator_too(tmp_path: Path) -> None:
    async with browser_env(tmp_path, {"/shop": SHOP}) as env:
        env.manager.settings.autonomous_approvals = True
        env.manager.settings.max_sessions = 4
        gateway = McpToolGateway(
            manager=env.manager, orchestrator=SimpleNamespace(), job_queue=SimpleNamespace(), tool_profile="full"
        )
        adapter = DecidingAdapter(REJECTED)
        orchestrator = BrowserOrchestrator(env.manager, SimpleNamespace(get=lambda _name: adapter))
        with acting_as(ALICE):
            session_id = await env.create("/shop")
            with pytest.raises(ApprovalRequiredError) as asked:
                await env.manager.execute_decision(session_id, REJECTED)
            await env.manager.reject(asked.value.approval.id, comment="no")
            forked = await gateway.call_tool(
                McpToolCallRequest(name="browser.fork_session", arguments={"session_id": session_id})
            )
            assert not forked.isError, forked.content[0].text
            others = {"a fork": forked.structuredContent["id"], "a new session": await env.create("/shop")}

            for name, other in others.items():
                assert env.manager.sessions[other].owner == "alice", name
                step = await orchestrator.step(
                    session_id=other, provider_name="openai", goal="buy the thing", workflow_profile="fast"
                )

                assert await env.manager.sessions[other].page.text_content("#status") == "unpaid", name
                assert step.status == "approval_required", (name, step.error)
                assert (await env.manager.approvals.get(step.execution["approval_id"])).status == "pending", name


async def test_after_a_rejection_in_a_session_nobody_owns_the_agents_fork_and_new_session_wait_too(
    tmp_path: Path,
) -> None:
    # The agent works under a named credential in a session nobody owns, which any operator may use; its fork and
    # its new session are its own.
    async with browser_env(tmp_path, {"/shop": SHOP}) as env:
        env.manager.settings.autonomous_approvals = True
        env.manager.settings.max_sessions = 4
        gateway = McpToolGateway(
            manager=env.manager, orchestrator=SimpleNamespace(), job_queue=SimpleNamespace(), tool_profile="full"
        )
        adapter = DecidingAdapter(REJECTED)
        orchestrator = BrowserOrchestrator(env.manager, SimpleNamespace(get=lambda _name: adapter))
        unowned = await env.create("/shop")
        assert env.manager.sessions[unowned].owner is None
        with acting_as(ALICE), pytest.raises(ApprovalRequiredError) as asked:
            await env.manager.execute_decision(unowned, REJECTED)
        await env.manager.reject(asked.value.approval.id, comment="no")

        with acting_as(ALICE):
            forked = await gateway.call_tool(
                McpToolCallRequest(name="browser.fork_session", arguments={"session_id": unowned})
            )
            assert not forked.isError, forked.content[0].text
            sessions = {
                "the session": unowned,
                "a fork": forked.structuredContent["id"],
                "a new session": await env.create("/shop"),
            }
            for name, session_id in sessions.items():
                step = await orchestrator.step(
                    session_id=session_id, provider_name="openai", goal="buy the thing", workflow_profile="fast"
                )

                assert await env.manager.sessions[session_id].page.text_content("#status") == "unpaid", name
                assert step.status == "approval_required", (name, step.error)
