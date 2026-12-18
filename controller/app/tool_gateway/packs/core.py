from __future__ import annotations

from ...tool_inputs import (
    AgentJobIdInput,
    ApprovalDecisionInput,
    AuthProfileNameInput,
    DeleteMemoryProfileInput,
    EmptyInput,
    ExecuteActionInput,
    ExecuteApprovalInput,
    GetMemoryProfileInput,
    ListAgentJobsInput,
    ListApprovalsInput,
    ListAuthProfilesInput,
    ListDownloadsInput,
    ListTabsInput,
    McpCreateSessionInput,
    ObserveInput,
    QueueAgentRunInput,
    QueueAgentStepInput,
    ReadDownloadInput,
    ResumeAgentJobInput,
    SaveAuthProfileInput,
    SaveAuthStateInput,
    SaveMemoryProfileInput,
    ScreenshotInput,
    SessionIdInput,
    SessionTailInput,
    TabActionInput,
    TakeoverInput,
)
from ..registry import ToolSpec


def register(registry, gateway):
    for spec in [
        ToolSpec(
            name="browser.create_session",
            description="Create a new browser session and optionally navigate to a start URL.",
            input_model=McpCreateSessionInput,
            handler=gateway._create_session,
            pack="sessions",
        ),
        ToolSpec(
            name="browser.save_memory_profile",
            description=(
                "Save a named memory profile with context from the current session. "
                "Loaded into future sessions via memory_profile=name in create_session."
            ),
            input_model=SaveMemoryProfileInput,
            handler=gateway._save_memory_profile,
            pack="memory_profiles",
            governed_kind="write",
        ),
        ToolSpec(
            name="browser.get_memory_profile",
            description="Retrieve a saved memory profile by name.",
            input_model=GetMemoryProfileInput,
            handler=gateway._get_memory_profile,
            pack="memory_profiles",
        ),
        ToolSpec(
            name="browser.list_memory_profiles",
            description="List all saved memory profiles.",
            input_model=EmptyInput,
            handler=gateway._list_memory_profiles,
            pack="memory_profiles",
        ),
        ToolSpec(
            name="browser.delete_memory_profile",
            description="Delete a named memory profile.",
            input_model=DeleteMemoryProfileInput,
            handler=gateway._delete_memory_profile,
            pack="memory_profiles",
            governed_kind="destructive",
        ),
        ToolSpec(
            name="browser.list_sessions",
            description=(
                "List live and persisted browser sessions, one reference each (id, name, status, "
                "live, current page, takeover URL). browser.get_session returns a full record."
            ),
            input_model=EmptyInput,
            handler=gateway._list_sessions,
            pack="sessions",
        ),
        ToolSpec(
            name="browser.get_session",
            description=(
                "Get the full record for one browser session by ID: the live session "
                "summary (status, current page, tabs) when the session is active, or the "
                "persisted session record when it has been closed. Use "
                "browser.list_sessions to discover session IDs."
            ),
            input_model=SessionIdInput,
            handler=gateway._get_session,
            pack="sessions",
        ),
        ToolSpec(
            name="browser.observe",
            description=(
                "Capture the current browser observation: interactables, tabs, console, and a "
                "perception summary. Presets: 'text' — no screenshot or OCR: interactables, "
                "accessibility tree and the first 2,000 characters of page text; for text-only "
                "models. 'fast' — screenshot only, returned as an image, no text/accessibility "
                "extraction; for vision models. 'normal' (default) — text plus a screenshot URL "
                "and OCR. 'rich' — normal with twice the interactables and 4,000 characters of "
                "text. To read a whole page, use browser.get_html with text_only=true. On Chrome's error page "
                "for a navigation the pre-request gate stopped, blocked_navigation says what was stopped and why."
            ),
            input_model=ObserveInput,
            handler=gateway._observe,
            pack="browse",
        ),
        ToolSpec(
            name="browser.screenshot",
            description=(
                "Capture the current viewport and return it as an image (plus its artifact URL), "
                "without the full observe payload."
            ),
            input_model=ScreenshotInput,
            handler=gateway._screenshot,
            pack="browse",
        ),
        ToolSpec(
            name="browser.get_console",
            description="Read recent browser console messages for an active session.",
            input_model=SessionTailInput,
            handler=gateway._get_console,
            pack="devtools",
        ),
        ToolSpec(
            name="browser.get_page_errors",
            description="Read recent uncaught page errors for an active session.",
            input_model=SessionTailInput,
            handler=gateway._get_page_errors,
            pack="devtools",
        ),
        ToolSpec(
            name="browser.get_request_failures",
            description="Read recent failed network requests for an active session.",
            input_model=SessionTailInput,
            handler=gateway._get_request_failures,
            pack="devtools",
        ),
        ToolSpec(
            name="browser.stop_trace",
            description="Finalize the current Playwright trace for an active session and return its artifact path.",
            input_model=SessionIdInput,
            handler=gateway._stop_trace,
            pack="devtools",
        ),
        ToolSpec(
            name="browser.list_auth_profiles",
            description="List reusable saved auth profiles that can be loaded into a new session.",
            input_model=ListAuthProfilesInput,
            handler=gateway._list_auth_profiles,
            pack="auth_profiles",
        ),
        ToolSpec(
            name="browser.get_auth_profile",
            description=(
                "Inspect one saved auth profile by name: its normalized name, storage-state "
                "metadata, and any saved profile metadata. Profiles are created with "
                "browser.save_auth_profile and loaded into new sessions via "
                "browser.create_session; discover names with browser.list_auth_profiles."
            ),
            input_model=AuthProfileNameInput,
            handler=gateway._get_auth_profile,
            pack="auth_admin",
        ),
        ToolSpec(
            name="browser.list_downloads",
            description="List files captured from browser downloads for one session.",
            input_model=ListDownloadsInput,
            handler=gateway._list_downloads,
            pack="downloads",
        ),
        ToolSpec(
            name="browser.read_download",
            description=(
                "Read a downloaded file as text (CSV, JSON, TXT, HTML, ...), by download_id "
                "from browser.list_downloads or, if omitted, the latest completed download. "
                "Paged like browser.get_html. Binary files (PDF, XLSX, images) are refused "
                "with their artifact URL. With PII scrubbing on, the text is scrubbed; pii_scrub "
                "says whether it was and how many redactions were made."
            ),
            input_model=ReadDownloadInput,
            handler=gateway._read_download,
            pack="downloads",
        ),
        ToolSpec(
            name="browser.list_tabs",
            description="List currently open tabs/pages for one session.",
            input_model=ListTabsInput,
            handler=gateway._list_tabs,
            pack="tabs",
        ),
        ToolSpec(
            name="browser.activate_tab",
            description=(
                "Bring one tab to the foreground so subsequent observations and actions "
                "target it. Tab indexes come from browser.list_tabs. Returns the activated "
                "index, the updated session summary, and the current tab list."
            ),
            input_model=TabActionInput,
            handler=gateway._activate_tab,
            pack="tabs",
        ),
        ToolSpec(
            name="browser.close_tab",
            description="Close one tab index if more than one tab is open.",
            input_model=TabActionInput,
            handler=gateway._close_tab,
            pack="tabs",
            governed_kind="write",
        ),
        ToolSpec(
            name="browser.execute_action",
            description=(
                "Execute one browser action (navigate, click, hover, type, press, "
                "select_option, scroll, …) in a session, using the same action schema the "
                "agent planner emits. Actions are policy-checked and audited, and governed "
                "actions may require a granted approval_id. Call browser.observe first to "
                "get targetable element IDs and selectors. Returns the action's verification "
                "(what changed) and an observation of the page after it (up to 20 interactables)."
            ),
            input_model=ExecuteActionInput,
            handler=gateway._execute_action,
            pack="browse",
            governed_kind="dynamic",
        ),
        ToolSpec(
            name="browser.save_auth_state",
            description="Save session storage state to the per-session auth-state root.",
            input_model=SaveAuthStateInput,
            handler=gateway._save_auth_state,
            pack="auth_admin",
            governed_kind="account_change",
        ),
        ToolSpec(
            name="browser.save_auth_profile",
            description="Save the current session storage state into a reusable named auth profile.",
            input_model=SaveAuthProfileInput,
            handler=gateway._save_auth_profile,
            pack="auth_profiles",
            governed_kind="account_change",
        ),
        ToolSpec(
            name="browser.request_human_takeover",
            description="Ask for a human to take over the shared browser desktop.",
            input_model=TakeoverInput,
            handler=gateway._takeover,
            pack="browse",
            governed_kind="write",
        ),
        ToolSpec(
            name="browser.close_session",
            description="Close a session and finalize its trace/artifacts.",
            input_model=SessionIdInput,
            handler=gateway._close_session,
            pack="browse",
            governed_kind="write",
        ),
        ToolSpec(
            name="browser.list_approvals",
            description="List pending or historical approval items.",
            input_model=ListApprovalsInput,
            handler=gateway._list_approvals,
            pack="approvals",
        ),
        ToolSpec(
            name="browser.approve_approval",
            description=(
                "Approve a pending approval item yourself. Refused unless the controller sets "
                "AUTONOMOUS_APPROVALS=true, and refused while an operator's rejection pauses the agent's own "
                "approvals; when refused, an operator approves it in the dashboard. Your approvals are recorded as "
                "decided_via=agent."
            ),
            input_model=ApprovalDecisionInput,
            handler=gateway._approve_approval,
            pack="approvals",
        ),
        ToolSpec(
            name="browser.reject_approval",
            description="Reject a pending approval item. Your rejections are recorded as decided_via=agent.",
            input_model=ApprovalDecisionInput,
            handler=gateway._reject_approval,
            pack="approvals",
        ),
        ToolSpec(
            name="browser.execute_approval",
            description="Execute an already approved action.",
            input_model=ExecuteApprovalInput,
            handler=gateway._execute_approval,
            pack="approvals",
        ),
        ToolSpec(
            name="browser.list_agent_jobs",
            description="List queued or completed browser-agent jobs.",
            input_model=ListAgentJobsInput,
            handler=gateway._list_agent_jobs,
            pack="agent_jobs",
        ),
        ToolSpec(
            name="browser.get_agent_job",
            description="Read one browser-agent job record.",
            input_model=AgentJobIdInput,
            handler=gateway._get_agent_job,
            pack="agent_jobs",
        ),
        ToolSpec(
            name="browser.resume_agent_job",
            description="Resume an interrupted, failed, or step-limited background agent run from checkpoints.",
            input_model=ResumeAgentJobInput,
            handler=gateway._resume_agent_job,
            pack="agent_jobs",
        ),
        ToolSpec(
            name="browser.discard_agent_job",
            description="Discard a queued or finished background agent job so operators can clear stale work.",
            input_model=AgentJobIdInput,
            handler=gateway._discard_agent_job,
            pack="agent_jobs",
        ),
        ToolSpec(
            name="browser.cancel_agent_job",
            description="Cancel a queued or running background agent job.",
            input_model=AgentJobIdInput,
            handler=gateway._cancel_agent_job,
            pack="agent_jobs",
        ),
        ToolSpec(
            name="browser.queue_agent_step",
            description="Queue one agent step for background execution.",
            input_model=QueueAgentStepInput,
            handler=gateway._queue_agent_step,
            pack="agent_jobs",
        ),
        ToolSpec(
            name="browser.queue_agent_run",
            description="Queue a short agent loop for background execution.",
            input_model=QueueAgentRunInput,
            handler=gateway._queue_agent_run,
            pack="agent_jobs",
        ),
        ToolSpec(
            name="browser.list_providers",
            description="List configured model providers for browser-agent orchestration.",
            input_model=EmptyInput,
            handler=gateway._list_providers,
            pack="agent_jobs",
        ),
    ]:
        registry.register(spec)
