"""
tool_inputs.py — Pydantic input models for McpToolGateway tool handlers.

Kept in a separate module so tool_gateway.py stays focused on dispatch
logic rather than schema definitions.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

from .harness.contracts import RUN_ID_PATTERN, TaskContract
from .models import (
    AGENT_RUN_MAX_STEPS,
    CDP_URL_SCHEMES,
    HTTP_URL_SCHEMES,
    PROXY_URL_SCHEMES,
    AgentJobStatus,
    AgentRunRequest,
    AgentStepRequest,
    ApprovalStatus,
    BrowserActionDecision,
    CreateSessionRequest,
    PerceptionPreset,
    ProtectionMode,
    ProviderName,
    StrictInputModel,
    WorkflowProfile,
    resolve_totp_hosts,
    validate_coordinate_pair,
    validate_url,
)
from .regex_guard import catastrophic_repeat
from .result_shaping import ResultDetail
from .url_safety import refuse_ambiguous_host, refuse_another_navigation_host
from .utils import holds_lone_surrogate, holds_lone_surrogate_in_a_key

__all__ = [
    "AgentJobIdInput",
    "AgentRunRequest",
    "AgentStepRequest",
    "ApprovalDecisionInput",
    "ApprovalIdInput",
    "AuthProfileNameInput",
    "CdpAttachInput",
    "CreateCronJobInput",
    "CreateProxyPersonaInput",
    "CreateSessionRequest",
    "McpCreateSessionInput",
    "CronJobIdInput",
    "DragDropInput",
    "EmptyInput",
    "EvalJsInput",
    "ExecuteActionInput",
    "ExecuteApprovalInput",
    "ExportScriptInput",
    "FindElementsInput",
    "ForkSessionInput",
    "GetCookiesInput",
    "GetNetworkLogInput",
    "GetPageHtmlInput",
    "GetRemoteAccessInput",
    "GetStorageInput",
    "HarnessGetStatusInput",
    "HarnessGetTraceInput",
    "HarnessGraduateInput",
    "HarnessListRunsInput",
    "HarnessSkillIdInput",
    "HarnessStartConvergenceInput",
    "ListAgentJobsInput",
    "ListApprovalsInput",
    "ListAuthProfilesInput",
    "ListDownloadsInput",
    "ListTabsInput",
    "ObserveInput",
    "ProxyPersonaNameInput",
    "QueueAgentRunInput",
    "QueueAgentStepInput",
    "ReadDownloadInput",
    "ReadinessCheckInput",
    "ResumeAgentJobInput",
    "SaveMemoryProfileInput",
    "SaveAuthProfileInput",
    "SaveAuthStateInput",
    "ScreenshotInput",
    "SessionIdInput",
    "SessionTailInput",
    "SetCookiesInput",
    "SetStorageInput",
    "SetViewportInput",
    "ShadowBrowseInput",
    "ShareSessionInput",
    "TabActionInput",
    "TakeoverInput",
    "TriggerCronJobInput",
    "VisionFindInput",
    "WaitForSelectorInput",
    "GetMemoryProfileInput",
    "DeleteMemoryProfileInput",
]


class EmptyInput(StrictInputModel):
    pass


class McpCreateSessionInput(StrictInputModel):
    """MCP input schema for browser.create_session: omits raw proxy_server/credentials so agents pick
    operator-configured proxy_persona entries instead of steering traffic to arbitrary proxy endpoints."""

    name: str | None = Field(default=None, min_length=1, max_length=200, description="Label shown in session lists.")
    start_url: str | None = Field(
        default=None,
        min_length=1,
        max_length=2000,
        description="Page to open once the session starts.",
    )
    storage_state_path: str | None = Field(
        default=None,
        min_length=1,
        max_length=500,
        description="Playwright storage-state file, relative to the auth directory. Not with auth_profile.",
    )
    auth_profile: str | None = Field(
        default=None,
        min_length=1,
        max_length=120,
        description="Start signed in from a saved auth profile (browser.list_auth_profiles).",
    )
    memory_profile: str | None = Field(
        default=None,
        min_length=1,
        max_length=120,
        description="Load a named memory profile into this session.",
    )
    proxy_persona: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        description="Named proxy configuration to route through.",
    )
    user_agent: str | None = Field(
        default=None, min_length=1, max_length=2000, description="User-Agent header to send instead of the default."
    )
    protection_mode: ProtectionMode | None = Field(
        default=None,
        description="Witness evidence mode; 'confidential' is stricter. Omitted: the deployment default.",
    )
    totp_secret: str | None = Field(
        default=None,
        max_length=500,
        repr=False,
        description="Base32 TOTP secret for this session's one-time codes, typed only on totp_hosts.",
    )
    totp_hosts: list[Annotated[str, Field(min_length=1, max_length=260)]] | None = Field(
        default=None,
        max_length=20,
        description=(
            'Hosts where one-time codes from totp_secret may be typed ("*.example.com" also matches '
            "subdomains). Defaults to the start_url host."
        ),
    )

    @model_validator(mode="after")
    def validate_auth_source(self) -> "McpCreateSessionInput":
        if self.storage_state_path and self.auth_profile:
            raise ValueError("Provide auth_profile or storage_state_path, not both")
        if self.start_url:
            refuse_another_navigation_host(self.start_url, field_name="start_url")
            self.start_url = validate_url(
                self.start_url,
                field_name="start_url",
                allowed_schemes=HTTP_URL_SCHEMES,
            )
        if self.totp_hosts is not None and not self.totp_secret:
            raise ValueError("totp_hosts requires totp_secret")
        if self.totp_secret:
            self.totp_hosts = resolve_totp_hosts(self.totp_hosts, self.start_url)
        return self


class HarnessStartConvergenceInput(StrictInputModel):
    contract: TaskContract
    session_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=120,
        description="Live session to run in; needs workflow_profile=governed.",
    )
    provider: ProviderName = "openai"
    mock_final_observation: dict[str, Any] | None = Field(
        default=None, description="Fixed final page (url, text) for a deterministic run with no browser."
    )
    max_attempts: int | None = Field(default=None, ge=1, le=20)

    @field_validator("contract")
    @classmethod
    def validate_metadata_keys(cls, value: TaskContract) -> TaskContract:
        _refuse_lone_surrogate_key(value.metadata, field_name="contract.metadata")
        return value

    @field_validator("mock_final_observation")
    @classmethod
    def validate_mock_final_url(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        _refuse_lone_surrogate_key(value, field_name="mock_final_observation")
        # Its url is shown with its credentials left out, read as a browser reads it (previews.py), so
        # one a browser reads as another host is refused, as the other URLs a preview redacts are.
        if value is not None and isinstance(value.get("url"), str):
            refuse_ambiguous_host(value["url"], field_name="mock_final_observation.url")
        return value


def _refuse_lone_surrogate_key(value: Any, *, field_name: str) -> None:
    """Refuse a value the input does not type when a key of a dict inside it holds a lone surrogate.

    The model refuses one in a key of the value's own (a dict[str, Any] types its keys), and nothing typed a key
    below: the call ran under workflow_profile=fast, and under governed it was answered "utf-8", the first
    argument of the error its arguments raised when they were written out for the approval. A lone surrogate in a
    string that is no key is still taken: the harness replaces it, and the approval shows it by its escape.
    """
    if holds_lone_surrogate_in_a_key(value):
        raise ValueError(f"{field_name} must not hold a lone surrogate (half of a UTF-16 pair) in a key")


class HarnessGetStatusInput(StrictInputModel):
    run_id: str = Field(
        min_length=1,
        max_length=120,
        pattern=RUN_ID_PATTERN,
        description=(
            "ID of the convergence run, as returned by harness.start_convergence or listed by harness.list_runs."
        ),
    )


class HarnessGetTraceInput(HarnessGetStatusInput):
    attempt_index: int | None = Field(default=None, ge=1, le=20, description="1-based attempt. Omitted: the latest.")


class HarnessListRunsInput(StrictInputModel):
    status: (
        Literal["created", "running", "converged", "unconverged", "failed", "over_budget", "cancelled", "interrupted"]
        | None
    ) = Field(
        default=None,
        description="Only return runs in this state. Omit to list runs in every state.",
    )
    limit: int = Field(
        default=50,
        ge=1,
        le=200,
        description="Maximum number of runs to return, newest first (1-200, default 50).",
    )


class HarnessSkillIdInput(StrictInputModel):
    skill_id: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")


class HarnessGraduateInput(HarnessGetStatusInput):
    pass


class SessionIdInput(StrictInputModel):
    session_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=120,
        description=(
            "Target session id, from browser.create_session or browser.list_sessions. Optional "
            "when exactly one session is live; observe and act tools create one when none is."
        ),
    )


class VerifyWitnessInput(SessionIdInput):
    """Verify the Witness receipt hash chain for one session scope."""


def _result_detail_field() -> Any:
    return Field(
        default="compact",
        description=(
            "'compact' (default) leaves out what choosing the next step does not need: the full "
            "session record (see browser.get_session), remote-access diagnostics and, for actions, "
            "the pre-action snapshot. 'full' returns the complete payload."
        ),
    )


class ObserveInput(SessionIdInput):
    # None → the deployment default (PERCEPTION_PRESET_DEFAULT, normally "normal")
    preset: PerceptionPreset | None = Field(
        default=None,
        description=(
            "text: page text and interactables, no screenshot. fast: screenshot and title only. "
            "normal: both. rich: more text and twice the interactables. Omitted: the deployment default."
        ),
    )
    limit: int = Field(default=40, ge=1, le=200, description="Most interactable elements to return.")
    detail: ResultDetail = _result_detail_field()


class SessionTailInput(SessionIdInput):
    limit: int = Field(default=20, ge=1, le=100)


class ScreenshotInput(SessionIdInput):
    label: str = Field(
        default="manual", min_length=1, max_length=120, description="Word added to the screenshot's file name."
    )


class ExecuteActionInput(SessionIdInput):
    approval_id: str | None = Field(
        default=None,
        description=(
            "ID of a granted approval that authorizes this action when the active "
            "policy requires one. Omit when the action does not need approval."
        ),
    )
    action: BrowserActionDecision = Field(
        description=(
            "The browser action to execute, in the shared action schema: an action type "
            "(navigate, click, type, scroll, wait, done, …) plus its arguments, e.g. a "
            "URL for navigate or an element selector/index for click and type."
        ),
    )
    detail: ResultDetail = _result_detail_field()


class SaveAuthStateInput(SessionIdInput):
    path: str = Field(min_length=1, max_length=500, description="File name, relative to the session's auth directory.")


class SaveAuthProfileInput(SessionIdInput):
    profile_name: str = Field(
        min_length=1,
        max_length=120,
        description="Name to save the signed-in state under; pass it to browser.create_session as auth_profile.",
    )


class SaveMemoryProfileInput(SessionIdInput):
    profile_name: str = Field(min_length=1, max_length=120)
    goal_summary: str = Field(default="", max_length=5000)
    completed_steps: list[str] = Field(default_factory=list)
    discovered_selectors: dict[str, str] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


class TakeoverInput(SessionIdInput):
    reason: str = Field(default="Manual review requested", description="What the human should do, shown to them.")


class ListDownloadsInput(SessionIdInput):
    pass


def _offset_field() -> Any:
    return Field(
        default=0,
        ge=0,
        description="Character to start from. A result with truncated=true gives the next_offset to continue from.",
    )


# The most characters a tool's max_chars accepts (the MCP DOM resource's cap too).
MAX_TOOL_RESULT_CHARS = 1_000_000


def _max_chars_field() -> Any:
    return Field(default=20_000, ge=1_000, le=MAX_TOOL_RESULT_CHARS, description="Most characters to return.")


class ReadDownloadInput(SessionIdInput):
    download_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        description="id from browser.list_downloads. Omit to read the most recent completed download.",
    )
    offset: int = _offset_field()
    max_chars: int = _max_chars_field()


class AuthProfileNameInput(StrictInputModel):
    profile_name: str = Field(
        min_length=1,
        max_length=120,
        description=("Name of the saved auth profile to inspect, as listed by browser.list_auth_profiles."),
    )


class GetMemoryProfileInput(StrictInputModel):
    profile_name: str = Field(min_length=1, max_length=120)


class DeleteMemoryProfileInput(StrictInputModel):
    profile_name: str = Field(min_length=1, max_length=120)


class ListAuthProfilesInput(StrictInputModel):
    pass


class ListTabsInput(SessionIdInput):
    pass


class TabActionInput(SessionIdInput):
    index: int = Field(
        ge=0,
        description=("Zero-based index of the target tab, as reported by browser.list_tabs."),
    )


class ApprovalIdInput(StrictInputModel):
    approval_id: str = Field(min_length=1, max_length=120)


class ApprovalDecisionInput(ApprovalIdInput):
    comment: str | None = Field(default=None, max_length=2000)


class ExecuteApprovalInput(ApprovalIdInput):
    detail: ResultDetail = _result_detail_field()


class ListApprovalsInput(StrictInputModel):
    status: ApprovalStatus | None = None
    session_id: str | None = Field(default=None, min_length=1, max_length=120)


class ListAgentJobsInput(StrictInputModel):
    status: AgentJobStatus | None = None
    session_id: str | None = Field(default=None, min_length=1, max_length=120)


class GetRemoteAccessInput(StrictInputModel):
    session_id: str | None = Field(default=None, min_length=1, max_length=120)


class ReadinessCheckInput(StrictInputModel):
    mode: Literal["normal", "confidential"] = Field(
        default="normal",
        description="confidential applies the stricter bar: shared isolation fails and ALLOWED_HOSTS=* warns.",
    )


class AgentJobIdInput(StrictInputModel):
    job_id: str = Field(min_length=1, max_length=120)


class ResumeAgentJobInput(AgentJobIdInput):
    max_steps: int | None = Field(
        default=None, ge=1, le=20, description="Steps to allow from here. Omitted: what the job was first given."
    )


class QueueAgentStepInput(SessionIdInput):
    request: AgentStepRequest


class QueueAgentRunInput(SessionIdInput):
    request: AgentRunRequest


class GetNetworkLogInput(SessionIdInput):
    limit: int = Field(default=100, ge=1, le=1000)
    method: str | None = Field(default=None, max_length=10, description="Only this HTTP method, such as GET.")
    url_contains: str | None = Field(default=None, max_length=500, description="Only URLs containing this text.")

    @field_validator("method")
    @classmethod
    def normalize_method(cls, value: str | None) -> str | None:
        if value is None:
            return None
        method = value.upper()
        if not method.isalpha():
            raise ValueError("method must contain only letters")
        return method


class ForkSessionInput(SessionIdInput):
    name: str | None = Field(default=None, max_length=200, description="Omitted: fork-of-<source name>.")
    start_url: str | None = Field(
        default=None,
        max_length=2000,
        description=(
            "Omitted: the source session's current URL, or a blank page when that is no URL to open (blank, "
            "data:, Chrome's error page for a stopped or failed navigation)."
        ),
    )
    proxy_persona: str | None = Field(
        default=None, min_length=1, max_length=200, description="Omitted: the source session's proxy persona."
    )
    user_agent: str | None = Field(
        default=None, min_length=1, max_length=2000, description="Omitted: the source session's User-Agent."
    )
    protection_mode: ProtectionMode | None = Field(
        default=None, description="Omitted: the source session's witness protection mode."
    )

    @field_validator("start_url")
    @classmethod
    def validate_start_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        refuse_another_navigation_host(value, field_name="start_url")
        return validate_url(value, field_name="start_url", allowed_schemes=HTTP_URL_SCHEMES)


# eval_js waits this long for its expression unless the call says otherwise, and never longer than the max.
EVAL_JS_DEFAULT_TIMEOUT_MS = 30_000
EVAL_JS_MAX_TIMEOUT_MS = 60_000


class EvalJsInput(SessionIdInput):
    expression: str = Field(
        min_length=1,
        max_length=50000,
        description="JavaScript expression or function source, evaluated in the page; returns its JSON value.",
    )
    timeout_ms: int | None = Field(
        default=None,
        ge=100,
        le=EVAL_JS_MAX_TIMEOUT_MS,
        description=(
            f"How long to wait for the expression, at most {EVAL_JS_MAX_TIMEOUT_MS}; omitted, "
            f"{EVAL_JS_DEFAULT_TIMEOUT_MS}. One that times out may still be running in the page."
        ),
    )
    approval_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=120,
        description=(
            "ID of the approval granted for exactly this expression. The first call returns "
            "status approval_required with an approval_id; call again with it once an operator approves."
        ),
    )


class WaitForSelectorInput(SessionIdInput):
    selector: str = Field(min_length=1, max_length=2000, description="CSS or Playwright selector.")
    timeout_ms: int = Field(default=10000, ge=100, le=60000, description="How long to wait before failing.")
    state: Literal["visible", "hidden", "attached", "detached"] = Field(
        default="visible", description="Condition to wait for, as in Playwright's wait_for_selector."
    )


class GetCookiesInput(SessionIdInput):
    urls: list[str] | None = Field(
        default=None, description="Only cookies that apply to these URLs. Omitted: all cookies."
    )

    @field_validator("urls")
    @classmethod
    def validate_urls(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        if not value:
            raise ValueError("urls must not be empty when provided")
        return [
            validate_url(item, field_name=f"urls[{index}]", allowed_schemes=HTTP_URL_SCHEMES)
            for index, item in enumerate(value)
        ]


class SetCookiesInput(SessionIdInput):
    cookies: list[dict[str, Any]] = Field(
        min_length=1,
        max_length=100,
        description="Playwright cookie objects: name, value, and either url or domain plus path.",
    )

    @model_validator(mode="after")
    def validate_cookies(self) -> "SetCookiesInput":
        for index, cookie in enumerate(self.cookies):
            if not isinstance(cookie, dict):
                raise ValueError(f"cookies[{index}] must be an object")
            # A cookie's values are free (Any), so pydantic does not refuse one as it does in a str field, such as
            # set_local_storage's key and value: the browser would store U+FFFD in its place, another cookie than
            # the one sent. What was sent is not repeated.
            if holds_lone_surrogate(cookie):
                raise ValueError(f"cookies[{index}] must not hold a lone surrogate (half of a UTF-16 pair)")
            name = str(cookie.get("name") or "").strip()
            value = cookie.get("value")
            domain = str(cookie.get("domain") or "").strip()
            url = str(cookie.get("url") or "").strip()
            if not name:
                raise ValueError(f"cookies[{index}] requires name")
            if value is None:
                raise ValueError(f"cookies[{index}] requires value")
            if not domain and not url:
                raise ValueError(f"cookies[{index}] requires domain or url")
            if url:
                validate_url(
                    url,
                    field_name=f"cookies[{index}].url",
                    allowed_schemes=HTTP_URL_SCHEMES,
                )
                refuse_ambiguous_host(str(cookie["url"]), field_name=f"cookies[{index}].url")
        return self


class GetStorageInput(SessionIdInput):
    storage_type: Literal["local", "session"] = "local"
    key: str | None = Field(default=None, max_length=500, description="One key to read. Omitted: every key.")


class SetStorageInput(SessionIdInput):
    storage_type: Literal["local", "session"] = "local"
    key: str = Field(min_length=1, max_length=500)
    value: str = Field(max_length=100000)


class SetViewportInput(SessionIdInput):
    width: int = Field(ge=320, le=3840)
    height: int = Field(ge=240, le=2160)


class FindElementsInput(SessionIdInput):
    selector: str | None = Field(
        default=None, min_length=1, max_length=2000, description="CSS or Playwright selector. Give this or query."
    )
    query: str | None = Field(
        default=None,
        min_length=1,
        max_length=500,
        description=(
            "Text or regex to search for across the page's text content, as an "
            "alternative to selector. Matching is case-insensitive in both modes. "
            "Returns matched elements plus surrounding text."
        ),
    )
    regex: bool = Field(
        default=False,
        description=(
            "Treat query as a regular expression (JavaScript syntax, 'gi' flags) "
            "instead of a plain-text substring match."
        ),
    )
    context: int = Field(
        default=0,
        ge=0,
        le=500,
        description="Characters of surrounding text to include around each match when query is used.",
    )
    limit: int = Field(default=20, ge=1, le=100, description="Most matches to return.")

    @model_validator(mode="after")
    def validate_selector_or_query(self) -> "FindElementsInput":
        if not self.selector and not self.query:
            raise ValueError("find_elements requires either selector or query")
        if self.selector and self.query:
            raise ValueError("find_elements accepts either selector or query, not both")
        return self

    @model_validator(mode="after")
    def refuse_catastrophic_regex(self) -> "FindElementsInput":
        # app.regex_guard: the classic shapes only, and not a proof; the 10 s guard on the read stays.
        if self.regex and self.query and (reason := catastrophic_repeat(self.query)):
            raise ValueError(reason)
        return self


class DragDropInput(SessionIdInput):
    source_selector: str | None = Field(default=None, max_length=2000)
    source_x: float | None = Field(
        default=None, description="Viewport x to drag from, with source_y. Not with source_selector."
    )
    source_y: float | None = None
    target_selector: str | None = Field(default=None, max_length=2000)
    target_x: float | None = Field(
        default=None, description="Viewport x to drop at, with target_y. Not with target_selector."
    )
    target_y: float | None = None

    @model_validator(mode="after")
    def validate_targets(self) -> "DragDropInput":
        validate_coordinate_pair(self.source_x, self.source_y, field_name="drag source coordinates")
        validate_coordinate_pair(self.target_x, self.target_y, field_name="drag target coordinates")
        if not (self.source_selector or (self.source_x is not None and self.source_y is not None)):
            raise ValueError("drag_drop requires source_selector or source_x+source_y")
        if not (self.target_selector or (self.target_x is not None and self.target_y is not None)):
            raise ValueError("drag_drop requires target_selector or target_x+target_y")
        return self


class ExportScriptInput(SessionIdInput):
    pass


class CdpAttachInput(StrictInputModel):
    cdp_url: str = Field(
        min_length=1, max_length=500, description="DevTools endpoint of a running Chrome, such as http://host:9222."
    )

    @field_validator("cdp_url")
    @classmethod
    def validate_cdp_url(cls, value: str) -> str:
        validate_url(value, field_name="cdp_url", allowed_schemes=CDP_URL_SCHEMES)
        return refuse_ambiguous_host(value, field_name="cdp_url")


class VisionFindInput(SessionIdInput):
    description: str = Field(min_length=1, max_length=500)
    take_screenshot: bool = True


class ShareSessionInput(SessionIdInput):
    ttl_minutes: int | None = Field(
        default=None,
        ge=1,
        le=1440,
        description="How long the share link works, in minutes: the deployment's default when not given.",
    )


class RevokeSessionShareInput(SessionIdInput):
    """End every share link of one session that has been minted so far."""


class ShadowBrowseInput(SessionIdInput):
    pass


class ProxyPersonaNameInput(StrictInputModel):
    name: str = Field(min_length=1, max_length=200)


class CreateProxyPersonaInput(StrictInputModel):
    name: str = Field(min_length=1, max_length=200)
    server: str = Field(min_length=1, max_length=500, description="Proxy URL such as http://host:port.")
    username: str | None = Field(default=None, max_length=200)
    password: str | None = Field(default=None, max_length=500, repr=False)
    description: str = Field(default="", max_length=500)

    @field_validator("server")
    @classmethod
    def validate_server(cls, value: str) -> str:
        return validate_url(value, field_name="server", allowed_schemes=PROXY_URL_SCHEMES)


class CronJobIdInput(StrictInputModel):
    job_id: str = Field(min_length=1, max_length=50)


class CreateCronJobInput(StrictInputModel):
    name: str = Field(min_length=1, max_length=200)
    # Limits match AgentRunRequest, which every fire builds from these values;
    # wider ones were accepted here and then failed on every run.
    goal: str = Field(min_length=1, max_length=4000)
    provider: ProviderName = "openai"
    schedule: str | None = Field(default=None, max_length=100)
    start_url: str | None = Field(default=None, max_length=2000)
    auth_profile: str | None = Field(default=None, max_length=200)
    proxy_persona: str | None = Field(default=None, max_length=200)
    max_steps: int = Field(default=20, ge=1, le=AGENT_RUN_MAX_STEPS)
    enabled: bool = True
    webhook_enabled: bool = False
    # Every run of the job starts under it. Over MCP the gateway sets it from the creating call's
    # workflow_profile, which tools/list advertises for every governed tool, so this field stays out
    # of the model's schema; a REST body (an operator) names it.
    workflow_profile: SkipJsonSchema[WorkflowProfile] = "fast"

    @field_validator("start_url")
    @classmethod
    def validate_start_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        # The operator approves the host shown; every run of the job opens the one a browser reads.
        refuse_ambiguous_host(value, field_name="start_url")
        return validate_url(value, field_name="start_url", allowed_schemes=HTTP_URL_SCHEMES)

    @model_validator(mode="after")
    def validate_trigger_mode(self) -> "CreateCronJobInput":
        if not self.schedule and not self.webhook_enabled:
            raise ValueError("create_cron_job requires schedule or webhook_enabled=true")
        return self


class TriggerCronJobInput(CronJobIdInput):
    webhook_key: str | None = Field(default=None, max_length=200)


class GetPageHtmlInput(SessionIdInput):
    # Deprecated and ignored: page.content() always returns the whole document,
    # so this never switched anything. Still accepted, so callers that send it
    # do not start failing validation, but no longer advertised in the tool
    # schema that every request carries.
    full_page: SkipJsonSchema[bool] = False
    text_only: bool = Field(
        default=False,
        description="Return the page's visible text instead of HTML: line breaks kept, table cells tab-separated.",
    )
    offset: int = _offset_field()
    max_chars: int = _max_chars_field()
