from __future__ import annotations

import functools
import logging
import re
from typing import Annotated, Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .url_safety import refuse_another_navigation_host

logger = logging.getLogger(__name__)

ProtectionMode = Literal["normal", "confidential"]
WitnessRemoteStatus = Literal["disabled", "idle", "healthy", "delivered", "failed"]

HTTP_URL_SCHEMES = ("http", "https")
PROXY_URL_SCHEMES = ("http", "https", "socks5", "socks5h")
CDP_URL_SCHEMES = ("http", "https", "ws", "wss")


class StrictInputModel(BaseModel):
    # allow_inf_nan: Python's JSON reader takes NaN, Infinity and a number too large for a float (1e999) as floats. A
    # coordinate or a scroll distance took one, Playwright refused it, and the caller was told the action had failed
    # and could be retried. Refused here, as an integer field refuses one ("Input should be a finite number").
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


def validate_url(
    value: str,
    *,
    field_name: str,
    allowed_schemes: tuple[str, ...],
) -> str:
    parsed = urlparse(value)
    scheme = parsed.scheme.strip().lower()
    if scheme not in allowed_schemes or not parsed.netloc:
        supported = ", ".join(allowed_schemes)
        raise ValueError(f"{field_name} must use one of: {supported}")
    return value


def validate_coordinate_pair(
    x: float | None,
    y: float | None,
    *,
    field_name: str,
) -> None:
    if (x is None) ^ (y is None):
        raise ValueError(f"{field_name} requires both x and y coordinates")


# One shape for every model name that reaches a URL path or a CLI argument: provider_model here, and the Codex host
# bridge (scripts/codex_host_bridge.py keeps a copy; a test pins the two together). The leading alphanumeric rules out
# a "-flag"; ".." is refused separately because "." is allowed inside a name.
MODEL_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,127}$"
_MODEL_NAME_RE = re.compile(MODEL_NAME_PATTERN)


def check_model_name(value: str | None) -> str | None:
    if value is not None and (not _MODEL_NAME_RE.fullmatch(value) or ".." in value):
        raise ValueError("model name must match " + MODEL_NAME_PATTERN + " and not contain '..'")
    return value


_TOTP_HOST_PATTERN = re.compile(r"(\*\.)?[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*")


def resolve_totp_hosts(hosts: list[str] | None, start_url: str | None) -> list[str]:
    """Where a session's one-time codes may be typed, normalized and checked.

    The TOTP autofill types a live code into any visible "code" field after
    every action, so without a bound a page the agent was sent to could read
    it. Explicit hosts win; otherwise the start_url host is the one place the
    caller has said the login happens. With neither there is no safe default.
    """
    if hosts:
        normalized = [host.strip().lower().rstrip(".") for host in hosts]
        for host in normalized:
            if not _TOTP_HOST_PATTERN.fullmatch(host):
                raise ValueError(f"totp_hosts entry {host!r} must be a host name, optionally prefixed with '*.'")
        return normalized
    start_host = (urlparse(start_url).hostname or "").lower().rstrip(".") if start_url else ""
    if not start_host:
        raise ValueError("totp_secret requires totp_hosts or a start_url, to bound where codes are typed")
    return [start_host]


def totp_host_allowed(host: str, patterns: list[str] | tuple[str, ...]) -> bool:
    host = host.lower().rstrip(".")
    for pattern in patterns:
        if pattern.startswith("*."):
            suffix = pattern[1:]
            if host == pattern[2:] or host.endswith(suffix):
                return True
        elif host == pattern:
            return True
    return False


class _WithApproval(StrictInputModel):
    """Mixin that adds an optional approval_id field to action request models."""

    approval_id: str | None = Field(default=None, min_length=1, max_length=120)


class CreateSessionRequest(StrictInputModel):
    name: str | None = Field(default=None, min_length=1, max_length=200, description="Label shown in session lists.")
    start_url: str | None = Field(
        default=None, min_length=1, max_length=2000, description="Page to open once the session starts."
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
        description="Named proxy configuration to route through. Not with proxy_server.",
    )
    proxy_server: str | None = Field(
        default=None,
        min_length=1,
        max_length=500,
        description="Proxy URL such as http://host:port. Omitted: the deployment default, if any.",
    )
    proxy_username: str | None = Field(default=None, max_length=200, description="Username for proxy_server.")
    proxy_password: str | None = Field(
        default=None, max_length=500, repr=False, description="Password for proxy_server."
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
    def validate_auth_source(self) -> "CreateSessionRequest":
        if self.storage_state_path and self.auth_profile:
            raise ValueError("Provide auth_profile or storage_state_path, not both")
        if self.proxy_persona and any((self.proxy_server, self.proxy_username, self.proxy_password)):
            raise ValueError("Provide proxy_persona or explicit proxy_server credentials, not both")
        if (self.proxy_username or self.proxy_password) and not self.proxy_server:
            raise ValueError("proxy_username and proxy_password require proxy_server")
        if self.start_url:
            # Checked by its host as navigate checks a URL: the session's first page is a navigation too.
            refuse_another_navigation_host(self.start_url, field_name="start_url")
            self.start_url = validate_url(
                self.start_url,
                field_name="start_url",
                allowed_schemes=HTTP_URL_SCHEMES,
            )
        if self.proxy_server:
            self.proxy_server = validate_url(
                self.proxy_server,
                field_name="proxy_server",
                allowed_schemes=PROXY_URL_SCHEMES,
            )
        if self.totp_hosts is not None and not self.totp_secret:
            raise ValueError("totp_hosts requires totp_secret")
        if self.totp_secret:
            self.totp_hosts = resolve_totp_hosts(self.totp_hosts, self.start_url)
        return self


class ClickRequest(StrictInputModel):
    selector: str | None = Field(default=None, min_length=1, max_length=2000)
    element_id: str | None = Field(default=None, min_length=1, max_length=500)
    x: float | None = None
    y: float | None = None

    @model_validator(mode="after")
    def validate_target(self) -> "ClickRequest":
        validate_coordinate_pair(self.x, self.y, field_name="click coordinates")
        if not (self.selector or self.element_id or (self.x is not None and self.y is not None)):
            raise ValueError("click requires element_id, selector, or x+y coordinates")
        return self


class TypeRequest(StrictInputModel):
    selector: str | None = Field(default=None, min_length=1, max_length=2000)
    element_id: str | None = Field(default=None, min_length=1, max_length=500)
    text: str = Field(min_length=1, max_length=5000)
    clear_first: bool = True
    sensitive: bool = False

    @model_validator(mode="after")
    def validate_target(self) -> "TypeRequest":
        if not (self.selector or self.element_id):
            raise ValueError("type requires element_id or selector")
        return self


class PressRequest(StrictInputModel):
    key: str = Field(min_length=1, max_length=120)


class ScrollRequest(StrictInputModel):
    delta_x: float = 0
    delta_y: float = 600


class SelectOptionRequest(StrictInputModel):
    selector: str | None = Field(default=None, min_length=1, max_length=2000)
    element_id: str | None = Field(default=None, min_length=1, max_length=500)
    value: str | None = Field(default=None, max_length=1000)
    label: str | None = Field(default=None, max_length=1000)
    index: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_choice(self) -> "SelectOptionRequest":
        if not (self.selector or self.element_id):
            raise ValueError("select_option requires element_id or selector")
        if self.value is None and self.label is None and self.index is None:
            raise ValueError("select_option requires value, label, or index")
        return self


class HoverRequest(StrictInputModel):
    selector: str | None = Field(default=None, min_length=1, max_length=2000)
    element_id: str | None = Field(default=None, min_length=1, max_length=500)
    x: float | None = None
    y: float | None = None

    @model_validator(mode="after")
    def validate_target(self) -> "HoverRequest":
        validate_coordinate_pair(self.x, self.y, field_name="hover coordinates")
        if not (self.selector or self.element_id or (self.x is not None and self.y is not None)):
            raise ValueError("hover requires element_id, selector, or x+y coordinates")
        return self


class WaitRequest(StrictInputModel):
    wait_ms: int = Field(default=0, ge=0, le=30000, description="Milliseconds to wait (max 30s)")


class NavigateRequest(StrictInputModel):
    url: str = Field(min_length=1, max_length=2000)

    @field_validator("url")
    @classmethod
    def validate_navigation_url(cls, value: str) -> str:
        refuse_another_navigation_host(value, field_name="url")
        return validate_url(value, field_name="url", allowed_schemes=HTTP_URL_SCHEMES)


class UploadRequest(_WithApproval):
    selector: str | None = Field(default=None, min_length=1, max_length=2000)
    element_id: str | None = Field(default=None, min_length=1, max_length=500)
    file_path: str = Field(min_length=1, max_length=500)
    approved: bool = False

    @model_validator(mode="after")
    def validate_target(self) -> "UploadRequest":
        if not (self.selector or self.element_id):
            raise ValueError("upload requires element_id or selector")
        return self


class SaveStorageStateRequest(StrictInputModel):
    path: str = Field(min_length=1, max_length=500, description="Relative path inside /data/auth")


class SaveAuthProfileRequest(StrictInputModel):
    profile_name: str = Field(min_length=1, max_length=120)


class HumanTakeoverRequest(StrictInputModel):
    reason: str = Field(default="Manual review requested", min_length=1, max_length=500)


class ScreenshotRequest(StrictInputModel):
    label: str = Field(default="manual", min_length=1, max_length=120)


class ShareSessionRequest(StrictInputModel):
    # None: the deployment's default (SHARE_TOKEN_TTL_MINUTES).
    ttl_minutes: int | None = Field(default=None, ge=1, le=1440)


class ExecuteActionRequest(StrictInputModel):
    approval_id: str | None = Field(default=None, min_length=1, max_length=120)
    action: "BrowserActionDecision"


class TabIndexRequest(StrictInputModel):
    index: int = Field(ge=0)


class OpenTabRequest(StrictInputModel):
    url: str | None = Field(default=None, min_length=1, max_length=2000)
    activate: bool = True

    @field_validator("url")
    @classmethod
    def validate_open_tab_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        refuse_another_navigation_host(value, field_name="url")
        return validate_url(value, field_name="url", allowed_schemes=HTTP_URL_SCHEMES)


PerceptionPreset = Literal["text", "fast", "normal", "rich"]


class ObserveRequest(StrictInputModel):
    # None → the deployment default (PERCEPTION_PRESET_DEFAULT, normally "normal")
    preset: PerceptionPreset | None = None
    limit: int = Field(default=40, ge=1, le=200)


class ImportAuthProfileRequest(StrictInputModel):
    archive_path: str = Field(min_length=1, max_length=500)
    overwrite: bool = False


class ScreenshotDiffResponse(BaseModel):
    changed_pixels: int
    changed_pct: float
    diff_url: str | None
    diff_path: str | None
    a_url: str
    b_url: str
    width: int
    height: int


ActionName = Literal[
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
    "request_human_takeover",
    "done",
]
# The actions that cannot change anything a site keeps (a navigation is a GET): risk "read" unless labelled
# otherwise, and class "read" in an action's result and in its receipt.
READ_ONLY_ACTIONS = frozenset({"navigate", "hover", "scroll", "wait", "reload", "go_back", "go_forward"})
ProviderName = Literal[
    "openai",
    "claude",
    "gemini",
    # OpenAI-compatible providers (one generic adapter): OpenRouter proxies ~every
    # frontier model; the rest are popular direct endpoints; openai_compatible is a
    # custom base URL for anything else (Ollama / vLLM / Azure / Together / Groq / ...).
    "openrouter",
    "xai",
    "deepseek",
    "minimax",
    "openai_compatible",
]
WorkflowProfile = Literal["fast", "governed"]
RiskCategory = Literal[
    "read",
    "write",
    "upload",
    "post",
    "payment",
    "account_change",
    "destructive",
]
ApprovalKind = Literal["write", "upload", "post", "payment", "account_change", "destructive"]
ApprovalStatus = Literal["pending", "approved", "rejected", "executed"]
# Who decided an approval: an operator (dashboard, REST API) or an agent
# (MCP, the built-in agent loop) under AUTONOMOUS_APPROVALS.
ApprovalDecider = Literal["operator", "agent"]
# What an approval may be spent on: a browser action, or a governed tool call
# the MCP gateway approves through a stand-in action it builds itself.
ApprovalOrigin = Literal["action", "tool_call"]
# How the field of the type an approval is asked for read (ApprovalRecord.field_read).
ApprovalFieldRead = Literal["plain", "secret", "unread"]
SessionStatus = Literal["active", "closed", "interrupted", "failed"]
AgentJobKind = Literal["agent_step", "agent_run"]
AgentJobStatus = Literal[
    "queued",
    "running",
    "cancelling",
    "completed",
    "failed",
    "interrupted",
    "cancelled",
    "discarded",
]
AgentStepStatus = Literal["acted", "done", "takeover", "approval_required", "error"]


class BrowserActionDecision(StrictInputModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    action: ActionName
    reason: str = Field(min_length=1, max_length=1000)
    confidence: float | None = Field(default=None, ge=0, le=1)
    risk_category: RiskCategory | None = None
    element_id: str | None = Field(default=None, min_length=1, max_length=500)
    selector: str | None = Field(default=None, min_length=1, max_length=2000)
    x: float | None = None
    y: float | None = None
    text: str | None = Field(default=None, min_length=1, max_length=5000)
    clear_first: bool = True
    sensitive: bool = False
    key: str | None = Field(default=None, min_length=1, max_length=120)
    value: str | None = Field(default=None, max_length=1000)
    label: str | None = Field(default=None, max_length=1000)
    index: int | None = Field(default=None, ge=0)
    delta_x: float = 0
    delta_y: float = 600
    wait_ms: int = Field(default=1000, ge=0, le=30000)
    url: str | None = Field(default=None, min_length=1, max_length=2000)
    file_path: str | None = Field(default=None, min_length=1, max_length=500)
    recipient: str | None = Field(default=None, min_length=1, max_length=200)
    platform: str | None = Field(default=None, min_length=1, max_length=120)
    username: str | None = Field(default=None, min_length=1, max_length=500)

    @model_validator(mode="after")
    def validate_action_requirements(self) -> "BrowserActionDecision":
        validate_coordinate_pair(self.x, self.y, field_name=f"{self.action} coordinates")
        if self.risk_category is None:
            if self.action in READ_ONLY_ACTIONS or self.action == "done":
                self.risk_category = "read"
            elif self.action == "upload":
                self.risk_category = "upload"
            elif self.action == "request_human_takeover":
                self.risk_category = "write"
            else:
                self.risk_category = "write"

        has_click_target = bool(self.element_id or self.selector or (self.x is not None and self.y is not None))
        has_locator_target = bool(self.element_id or self.selector)

        if self.action in {"click", "hover"} and not has_click_target:
            raise ValueError(f"{self.action} requires element_id, selector, or x+y coordinates")
        if self.action == "select_option":
            if not has_locator_target:
                raise ValueError("select_option requires element_id or selector")
            if self.value is None and self.label is None and self.index is None:
                raise ValueError("select_option requires value, label, or index")
        if self.action == "type":
            if not has_locator_target:
                raise ValueError("type requires element_id or selector")
            if not self.text:
                raise ValueError(f"{self.action} requires text")
        if self.action == "press" and not self.key:
            raise ValueError("press requires key")
        if self.action == "navigate":
            if not self.url:
                raise ValueError("navigate requires url")
            # An approval shows the url: a host a browser reads otherwise would be approved for another.
            refuse_another_navigation_host(self.url, field_name="url")
            self.url = validate_url(self.url, field_name="url", allowed_schemes=HTTP_URL_SCHEMES)
        if self.action == "upload":
            if not has_locator_target:
                raise ValueError("upload requires element_id or selector")
            if not self.file_path:
                raise ValueError("upload requires file_path")
        return self


CONTEXT_HINTS_MAX_CHARS = 4000


@functools.cache
def warn_upload_approved_is_ignored() -> None:
    """Log once per process that a request set `upload_approved`, which nothing reads."""
    logger.warning(
        "a request set upload_approved, which is deprecated and ignored: an upload that needs an approval "
        "gets one through the approval queue (approval_id)"
    )


class AgentStepRequest(StrictInputModel):
    provider: ProviderName
    goal: str = Field(min_length=1, max_length=4000)
    provider_model: str | None = None
    workflow_profile: WorkflowProfile = Field(
        default="fast",
        description=(
            "fast preserves direct execution; governed requires approval before write-sensitive "
            "agent actions and adds conservative review guidance plus richer audit context."
        ),
    )
    observation_limit: int = Field(default=40, ge=1, le=100)
    context_hints: str | None = Field(default=None, max_length=CONTEXT_HINTS_MAX_CHARS)
    upload_approved: bool = Field(
        default=False,
        deprecated=True,
        description=(
            "Deprecated and ignored. An upload that needs an approval gets one through the approval queue: "
            "pass its approval_id."
        ),
    )
    approval_id: str | None = Field(default=None, min_length=1, max_length=120)

    @field_validator("provider_model")
    @classmethod
    def _provider_model_is_a_model_name(cls, value: str | None) -> str | None:
        return check_model_name(value)

    @field_validator("upload_approved")
    @classmethod
    def _upload_approved_is_ignored(cls, value: bool) -> bool:
        if value:
            warn_upload_approved_is_ignored()
        return value


AGENT_RUN_MAX_STEPS = 20
# The checkpoints a resume hands on: the last six, as much of the run as a planner's prompt shows of its own.
RESUME_CHECKPOINTS_MAX = 6


class ResumeCheckpoint(StrictInputModel):
    """One completed step of the run a resumed run continues.

    Its url and title came from a page, so a planner's prompt shows it as page data (inside the observation's JSON), and
    never as operator text. Bounded as `context_hints` is.
    """

    step_index: int = Field(ge=1)
    status: AgentStepStatus
    action: str | None = Field(default=None, max_length=120)
    url: str | None = Field(default=None, max_length=500)
    title: str | None = Field(default=None, max_length=200)


class AgentRunRequest(AgentStepRequest):
    max_steps: int = Field(default=6, ge=1, le=AGENT_RUN_MAX_STEPS)
    resume_checkpoints: list[ResumeCheckpoint] | None = Field(
        default=None,
        max_length=RESUME_CHECKPOINTS_MAX,
        description=(
            "Set by a resume: the completed steps of the run it continues, which the planner is shown as page data. "
            "An empty list marks a resume of a run that completed none. Omit it for a new run."
        ),
    )


class AgentResumeRequest(StrictInputModel):
    max_steps: int | None = Field(
        default=None,
        ge=1,
        le=20,
        description="Override the number of steps to run when resuming a job.",
    )


class ProviderInfo(BaseModel):
    provider: ProviderName
    configured: bool
    model: str | None = None
    auth_mode: str = "api"
    detail: str | None = None
    login_command: str | None = None


class AgentStepResult(BaseModel):
    provider: ProviderName
    model: str
    goal: str
    workflow_profile: WorkflowProfile = "fast"
    status: AgentStepStatus
    observation: dict[str, Any]
    decision: dict[str, Any]
    execution: dict[str, Any] | None = None
    usage: dict[str, Any] | None = None
    raw_text: str | None = None
    error: str | None = None
    error_code: int | None = None


class AgentRunResult(BaseModel):
    provider: ProviderName
    model: str
    goal: str
    workflow_profile: WorkflowProfile = "fast"
    status: Literal["acted", "done", "takeover", "approval_required", "error", "max_steps_reached"]
    steps: list[AgentStepResult]
    final_session: dict[str, Any]


class ApprovalRecord(BaseModel):
    id: str
    session_id: str
    kind: ApprovalKind
    status: ApprovalStatus
    created_at: str
    updated_at: str
    reason: str
    controller_reason: str | None = None
    action: BrowserActionDecision
    observation: dict[str, Any] | None = None
    decision_comment: str | None = None
    decided_at: str | None = None
    decided_via: ApprovalDecider | None = None
    # The token-verified operator who decided (verified_operator()), an agent's too: the one it acts for. None when
    # no named credential proved one, and for a record stored before the field existed.
    decided_by: str | None = None
    approved_expires_at: str | None = None
    executed_at: str | None = None
    # The token-verified operator who asked (None when unowned). A session
    # approval is governed by the session's owner; this is what governs one in
    # CONTROLLER_SCOPE, which has no session to ask.
    owner: str | None = None
    # Recorded by the server, never taken from a caller: the stand-in's fields
    # are ones any caller can write, so only this says a gateway built it. A
    # record stored before the field existed loads as an action approval.
    origin: ApprovalOrigin = "action"
    # A tool call's whole arguments, as the operator may view them (GET /approvals/{id}/arguments):
    # the preview's text uncut, credentials left out by tool and path, kept beside the record and
    # removed once the call spends the approval. The size and sha256 of that text stay here: not the
    # digest the approval binds (the stand-in's text hashes the call's own arguments, credentials and
    # all). None for an action approval, whose record is the whole action.
    arguments_size: int | None = None
    arguments_sha256: str | None = None
    # Recorded by the server, for a type the caller did not mark sensitive: how its field's attributes read when the
    # approval was asked for, and at each later request for the same action that reused the record while it was
    # pending (ApprovalStore.create_or_reuse_pending). Only "plain" shows the type's text in what the approval
    # shows (app.approval_display); the text is kept here whatever this says, where the action retried with the
    # approval is matched.
    # - "plain": they did not say secret.
    # - "secret": they did, at any read. It stays: a field once read as secret is hidden though a later read finds
    #   it plain (a password field whose "show password" is on).
    # - "unread": no read has answered yet (the field not on the page, the page busy), or the record was stored
    #   before 1.18.0 and does not say. The next read that answers settles it.
    # Any other approval leaves it "unread", and nothing of it is hidden for that.
    field_read: ApprovalFieldRead = "unread"


class ApprovalDecisionRequest(StrictInputModel):
    comment: str | None = Field(default=None, max_length=2000)


class OperatorIdentity(BaseModel):
    id: str
    name: str | None = None
    # "token" — proven by a named bearer credential. "header" — asserted by the
    # caller and not verified. "anonymous" — not claimed at all. Authorization
    # may only ever rely on "token"; the other two are attribution.
    source: str = "anonymous"
    # What X-Operator-Id claimed, when it disagreed with the verified identity.
    # Recorded rather than dropped: a caller asserting someone else's id is a
    # fact worth having in the audit trail.
    asserted_id: str | None = None


class WitnessRemoteState(BaseModel):
    configured: bool = False
    required: bool = False
    tenant_id: str | None = None
    status: WitnessRemoteStatus = "disabled"
    last_error: str | None = None
    last_checked_at: str | None = None
    last_attempted_at: str | None = None
    last_delivered_at: str | None = None


class AgentJobCheckpoint(BaseModel):
    step_index: int = Field(ge=1)
    created_at: str
    status: AgentStepStatus
    action: str | None = None
    reason: str | None = None
    url: str | None = None
    title: str | None = None
    error: str | None = None


class SessionRecord(BaseModel):
    id: str
    name: str
    created_at: str
    updated_at: str
    status: SessionStatus
    live: bool = False
    current_url: str
    title: str
    artifact_dir: str
    takeover_url: str
    remote_access: dict[str, Any]
    isolation: dict[str, Any] = Field(default_factory=dict)
    auth_state: dict[str, Any] = Field(default_factory=dict)
    downloads: list[dict[str, Any]] = Field(default_factory=list)
    last_action: str | None = None
    trace_path: str | None = None
    proxy_persona: str | None = None
    protection_mode: ProtectionMode = "normal"
    witness_remote: WitnessRemoteState = Field(default_factory=WitnessRemoteState)
    # The token-verified operator who created it; None for an unowned session.
    owner: str | None = None
    # Why the controller closed it itself (action_errors.SESSION_CLOSED_GATE_LOST); None for a close it was asked for.
    close_reason: str | None = None

    @field_validator("downloads")
    @classmethod
    def _without_server_paths(cls, downloads: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """A download record saved before STORE-40 named its file's path on the server: left out wherever a stored
        record is read (GET /sessions/{id}, the session listing, list_downloads), as a record holds none since."""
        return [{key: value for key, value in item.items() if key != "path"} for item in downloads]


class AgentJobRecord(BaseModel):
    id: str
    session_id: str
    kind: AgentJobKind
    status: AgentJobStatus
    created_at: str
    updated_at: str
    request: dict[str, Any]
    parent_job_id: str | None = None
    checkpoints: list[AgentJobCheckpoint] = Field(default_factory=list)
    operator: OperatorIdentity | None = None
    result: dict[str, Any] | None = None
    error: str | None = None


class AuditEvent(BaseModel):
    id: str
    timestamp: str
    event_type: str
    status: str
    action: str | None = None
    session_id: str | None = None
    approval_id: str | None = None
    job_id: str | None = None
    operator: OperatorIdentity
    details: dict[str, Any] = Field(default_factory=dict)


class McpToolDescriptor(BaseModel):
    name: str
    description: str
    inputSchema: dict[str, Any]
    annotations: dict[str, bool] | None = None


class McpToolCallRequest(BaseModel):
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class McpToolCallContent(BaseModel):
    type: Literal["text"] = "text"
    text: str


class McpImageContent(BaseModel):
    type: Literal["image"] = "image"
    data: str  # base64
    mimeType: str


McpContentBlock = Annotated[McpToolCallContent | McpImageContent, Field(discriminator="type")]


class McpToolCallResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    content: list[McpContentBlock]
    structuredContent: Any | None = None
    isError: bool = False
    meta: dict[str, Any] | None = Field(default=None, alias="_meta")


BROWSER_ACTION_SCHEMA = BrowserActionDecision.model_json_schema()
