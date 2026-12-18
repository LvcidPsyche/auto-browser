from __future__ import annotations

import asyncio
import base64
import difflib
import hashlib
import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Literal, get_args

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from pydantic import BaseModel, ValidationError

from ..action_errors import (
    BROWSER_UNREACHABLE,
    BROWSER_UNREACHABLE_DETAIL,
    BrowserActionError,
    BrowserUnreachableError,
    SessionNotFoundError,
)
from ..admin_operators import require_admin_operator
from ..approval_display import shown_code_points
from ..approvals import (
    CONTROLLER_SCOPE,
    ApprovalRefusal,
    ApprovalRequiredError,
    given_back_notes,
    held_for_execution,
    tool_call_effect_started,
)
from ..browser.element_ids import refuse_selector_hint
from ..browser.page_read import MOVED_DETAIL, PAGE_READ_TIMEOUT_SECONDS, bounded, locked_read, start_read
from ..browser.request_gate import block_summary
from ..browser.services.diagnostics import checked_screenshot
from ..browser_sandbox import browser_sandbox_status
from ..browser_scripts import (
    FIND_ELEMENTS_SELECTOR_SCRIPT,
    FIND_ELEMENTS_TEXT_SCRIPT,
    PAGE_TEXT_SCRIPT,
    STORAGE_READ_SCRIPT,
    cap_found_elements,
)
from ..cron_service import CronJobDisabledError
from ..models import (
    ActionName,
    ApprovalOrigin,
    BrowserActionDecision,
    McpImageContent,
    McpToolCallContent,
    McpToolCallRequest,
    McpToolCallResponse,
    WorkflowProfile,
)
from ..readiness import run_readiness_checks
from ..result_shaping import inline_screenshot_path, shape_mcp_result
from ..run_as import controller_user_status
from ..session_ownership import verified_operator
from ..session_share import ensure_links_revocable, mint_share_token, revoke_share_links
from ..tool_inputs import (
    EVAL_JS_DEFAULT_TIMEOUT_MS,
    MAX_TOOL_RESULT_CHARS,
    AgentJobIdInput,
    ApprovalDecisionInput,
    AuthProfileNameInput,
    CdpAttachInput,
    CreateCronJobInput,
    CreateProxyPersonaInput,
    CronJobIdInput,
    DeleteMemoryProfileInput,
    DragDropInput,
    EmptyInput,
    EvalJsInput,
    ExecuteActionInput,
    ExecuteApprovalInput,
    ExportScriptInput,
    FindElementsInput,
    ForkSessionInput,
    GetCookiesInput,
    GetMemoryProfileInput,
    GetNetworkLogInput,
    GetPageHtmlInput,
    GetRemoteAccessInput,
    GetStorageInput,
    HarnessGetStatusInput,
    HarnessGetTraceInput,
    HarnessGraduateInput,
    HarnessListRunsInput,
    HarnessSkillIdInput,
    HarnessStartConvergenceInput,
    ListAgentJobsInput,
    ListApprovalsInput,
    ListAuthProfilesInput,
    ListDownloadsInput,
    ListTabsInput,
    McpCreateSessionInput,
    ObserveInput,
    ProxyPersonaNameInput,
    QueueAgentRunInput,
    QueueAgentStepInput,
    ReadDownloadInput,
    ReadinessCheckInput,
    ResumeAgentJobInput,
    RevokeSessionShareInput,
    SaveAuthProfileInput,
    SaveAuthStateInput,
    SaveMemoryProfileInput,
    ScreenshotInput,
    SessionIdInput,
    SessionTailInput,
    SetCookiesInput,
    SetStorageInput,
    SetViewportInput,
    ShadowBrowseInput,
    ShareSessionInput,
    TabActionInput,
    TakeoverInput,
    VerifyWitnessInput,
    VisionFindInput,
    WaitForSelectorInput,
)
from ..utils import capped_for_log, error_text, error_text_for_log, json_key, json_safe, quoted_for_log
from .drag import drag_drop
from .packs import register_all
from .previews import preview_arguments
from .registry import QUEUE_TOOLS, ToolRegistry, ToolSpec
from .selection import withheld_tool_message
from .write_records import cookie_digest, recorded_write

logger = logging.getLogger(__name__)

# Bound on the in-page text walk for find_elements' query mode — a
# catastrophically backtracking regex would otherwise hang the read
# (and the session) indefinitely.
FIND_ELEMENTS_QUERY_TIMEOUT_SECONDS = 10.0
# How much longer the isolated world waits for a read than the read's own timeout (that walk's, or a page read's
# PAGE_READ_TIMEOUT_SECONDS), so the world's deadline (ACTION_TIMEOUT_MS, which can be shorter) never reports the page
# as not answering before that timeout does (NAV-12, review of c5).
WORLD_PAD_SECONDS = 5.0
PAGE_READ_WORLD_TIMEOUT_MS = int((PAGE_READ_TIMEOUT_SECONDS + WORLD_PAD_SECONDS) * 1000)
# The world's setup messages (the session's attach, the frame tree, the world's creation) share one deadline,
# counted from the start of the call and below a page read's own timeout, not past it as its script is: a page busy
# for longer than ACTION_TIMEOUT_MS still gets its read, and a setup unfinished at the deadline ends as
# page_not_responding, its session dropped and detached, before the read's own timeout (review of c6).
WORLD_SETUP_MARGIN_SECONDS = 2.0
PAGE_READ_SETUP_TIMEOUT_MS = int((PAGE_READ_TIMEOUT_SECONDS - WORLD_SETUP_MARGIN_SECONDS) * 1000)
# find_elements' query mode has its own, shorter timeout, and the same margin under it: a setup that hangs there is the
# page not answering, not a pattern that backtracks.
FIND_ELEMENTS_QUERY_SETUP_TIMEOUT_MS = int((FIND_ELEMENTS_QUERY_TIMEOUT_SECONDS - WORLD_SETUP_MARGIN_SECONDS) * 1000)

# What one entry of a storage read costs beyond its key and value in a tool's answer, which json.dumps writes with its
# default separators: the four quotes, ": " and ", ".
STORAGE_ENTRY_OVERHEAD_CHARS = 8

# How long past its timeout a wait whose page moved is refused, matched or not: an unmatched wait's
# answer comes after Playwright's own timer and an IPC round trip, which fall inside the pad.
MOVED_PAD_SECONDS = 0.25

# Tools allowed to create a session on demand when session_id is omitted and no
# session is live — the first call an agent makes is almost always one of these.
# Everything else resolves an omitted session_id only when exactly one session
# is live; creating a session as a side effect of, say, close_tab helps nobody.
# In the order the no_session error suggests them when create_session is not served.
SESSION_STARTER_TOOLS = (
    "browser.observe",
    "browser.execute_action",
    "browser.get_html",
    "browser.find_elements",
    "browser.screenshot",
    "browser.wait_for_selector",
)
IMPLICIT_SESSION_CREATE_TOOLS = frozenset(SESSION_STARTER_TOOLS)
# The tools whose approval_id is what they act on, not an approval presented for the call itself.
APPROVAL_DECISION_TOOLS = frozenset({"browser.approve_approval", "browser.reject_approval", "browser.execute_approval"})
# The tools whose lookup answers an id it does not hold with a KeyError that names the id and nothing else: the
# argument that holds the id, and what the call is told (_unknown_id_message), in the wording of an unknown session.
# By tool: job_id is a cron job's argument too, and profile_name a memory profile's.
_NO_AGENT_JOB = ("job_id", "No agent job with id {}. List agent jobs to find one.")
UNKNOWN_ID_ANSWERS: dict[str, tuple[str, str]] = {
    "browser.get_agent_job": _NO_AGENT_JOB,
    "browser.resume_agent_job": _NO_AGENT_JOB,
    "browser.discard_agent_job": _NO_AGENT_JOB,
    "browser.cancel_agent_job": _NO_AGENT_JOB,
    "browser.get_auth_profile": ("profile_name", "No auth profile named {}. List auth profiles to find one."),
}


# Characters of a governed tool call's arguments shown to the approving operator.
_APPROVAL_PREVIEW_CHARS = 600
# One character of a json.dumps(ensure_ascii=True) text: past the BMP as its surrogate pair of escapes, as
# another escape (\u202e, \n, \\), or as itself. The preview is cut between two of them.
_JSON_CHARACTER = re.compile(r"\\ud[89ab][0-9a-f]{2}\\u[0-9a-f]{4}|\\u[0-9a-f]{4}|\\.|.", re.DOTALL)


# A viewport PNG is typically well under 1 MB. Anything past this is not worth
# putting in a model's context; the text result still carries its URL.
_INLINE_IMAGE_MAX_BYTES = 4 * 1024 * 1024
_INLINE_IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
# Why a screenshot the result was to carry was withheld (image_omitted): a closed set, never a path or an error's text.
ImageOmitted = Literal["no_artifact_root", "outside_artifact_root", "unsupported_type", "unreadable", "too_large"]


def _page_of(content: str, *, offset: int, max_chars: int) -> dict[str, Any]:
    """One page of a long text result, and where the next one starts."""
    end = offset + max_chars
    truncated = end < len(content)
    return {
        "content": content[offset:end],
        "offset": offset,
        "total_chars": len(content),
        "truncated": truncated,
        "next_offset": end if truncated else None,
    }


def _cut_between_characters(dumped: str, limit: int) -> str:
    """The longest start of a json.dumps text within ``limit`` characters that splits none of its escapes.

    Cut inside one, the preview ended in \\u202 and did not say that a bidi
    override came next. Read from the start: an escaped backslash before plain
    u202e reads as an escape from its end.
    """
    end = 0
    for character in _JSON_CHARACTER.finditer(dumped):
        if character.end() > limit:
            break
        end = character.end()
    return dumped[:end]


def _read_inline_image(path: Path) -> bytes | None:
    if path.stat().st_size > _INLINE_IMAGE_MAX_BYTES:
        return None
    return path.read_bytes()


_ACTION_NAMES = frozenset(get_args(ActionName))
# A tuple, and not a set: a non-string a client sends, a list included, can be compared with it (_pop_policy_profile).
_WORKFLOW_PROFILES = get_args(WorkflowProfile)


def _json_safe_detail(detail: dict[str, Any]) -> dict[str, Any]:
    """An error's detail as strictly as a result (json_safe), less any entry that cannot be: an error answer
    still goes out, with what it can say."""
    safe: dict[str, Any] = {}
    for key, value in detail.items():
        try:
            safe[json_key(key)] = json_safe(value)
        except (TypeError, ValueError, RecursionError) as exc:
            logger.warning("left %s out of an error's detail: %s", quoted_for_log(key), error_text_for_log(exc))
    return safe


def _error_text(err: dict[str, Any]) -> str:
    # Pydantic prefixes a validator's own message with "Value error, ", which
    # reads as noise to the agent that has to fix the call.
    return str(err["msg"]).removeprefix("Value error, ")


class McpToolGateway:
    def __init__(
        self,
        *,
        manager,
        orchestrator,
        job_queue,
        tool_profile: str = "curated",
        tool_packs: str = "",
        cron_service=None,
        share_manager=None,
        proxy_store=None,
        vision_targeter=None,
        harness_service=None,
        metrics=None,
    ):
        self.manager = manager
        self.orchestrator = orchestrator
        self.job_queue = job_queue
        self.cron_service = cron_service
        self.share_manager = share_manager
        self.proxy_store = proxy_store
        self.vision_targeter = vision_targeter
        self.harness_service = harness_service
        self.metrics = metrics
        # Serializes creating the implicit session: two session-less calls at once each saw no live session and
        # each created one. Keyed by the owner a create records (verified_operator), which is whose listing shows it.
        self._implicit_session_locks: dict[str | None, asyncio.Lock] = {}
        self._registry = ToolRegistry(
            tool_profile=tool_profile,
            tool_packs=tool_packs,
            experimental_enabled=self._experimental_enabled,
        )
        self.tool_selection = self._registry.selection
        self.tool_profile = self.tool_selection.profile
        register_all(self._registry, self)
        if self.vision_targeter is None:
            self._registry.unregister("browser.find_by_vision")
            if "vision" in self.tool_selection.requested and "vision" in self.tool_selection.packs:
                logger.warning(
                    "MCP_TOOL_PACKS adds vision, but no vision model is configured (set ANTHROPIC_API_KEY): "
                    "browser.find_by_vision is not listed"
                )
        self._tools = self._registry.tools
        logger.info("MCP tools: %s, %d tools listed", self.tool_selection.describe(), len(self._tools))

    def _experimental_enabled(self, name: str | None) -> bool:
        return name is None

    def list_tools(self) -> list[dict[str, Any]]:
        return self._registry.list_tools()

    async def call_tool(self, payload: McpToolCallRequest) -> McpToolCallResponse:
        started = time.perf_counter()
        metric_tool = payload.name if self._registry.get(payload.name) is not None else "__unknown__"
        status = "error"
        try:
            response = await self._call_tool(payload)
            status = "error" if response.isError else "ok"
            duration_seconds = time.perf_counter() - started
            response.meta = self._tool_response_meta(
                existing=response.meta,
                tool=metric_tool,
                status=status,
                duration_seconds=duration_seconds,
            )
            return response
        finally:
            if self.metrics is not None:
                duration_seconds = time.perf_counter() - started
                try:
                    self.metrics.record_mcp_tool_call(
                        tool=metric_tool,
                        status=status,
                        duration_seconds=duration_seconds,
                    )
                except Exception:
                    logger.warning("failed to record MCP tool metrics for %s", metric_tool, exc_info=True)

    async def _call_tool(self, payload: McpToolCallRequest) -> McpToolCallResponse:
        spec = self._registry.get(payload.name)
        if spec is None:
            pack = self._registry.withheld_pack(payload.name)
            if pack is not None:
                return self._error_response(withheld_tool_message(payload.name, pack, self.tool_selection, self._tools))
            return self._error_response(self._unknown_tool_message(payload.name))

        try:
            raw_arguments = dict(payload.arguments or {})
            policy_profile = self._pop_policy_profile(spec, raw_arguments)
            policy_approval_id = self._pop_policy_approval_id(spec, raw_arguments)
            if spec.name == "browser.eval_js":
                # Arbitrary JavaScript in an authenticated page is never ungoverned.
                # This used to be an error unless the caller passed
                # workflow_profile=governed — a parameter the tool's schema never
                # advertised — so the tool in the default set could only fail.
                # The server now routes every call through approval itself.
                policy_profile = "governed"
            if spec.name == "browser.create_cron_job":
                # The job's runs keep what the creating caller was held to. Read before
                # the force override below: force decides at call time (the orchestrator
                # applies it to every run), and is not stored on the job.
                raw_arguments["workflow_profile"] = "governed" if policy_profile == "governed" else "fast"
            if (
                spec.name in QUEUE_TOOLS
                and policy_profile == "governed"
                and isinstance(raw_arguments.get("request"), dict)
            ):
                # As for a cron job: a governed caller's queued run or step runs governed, whatever its request
                # names. A fast caller's request keeps its own profile.
                raw_arguments["request"] = {**raw_arguments["request"], "workflow_profile": "governed"}
            if spec.governed_kind is not None and self.manager.settings.force_governed_approvals:
                # workflow_profile is the caller's argument, and the caller is
                # the agent the approval is meant to check: on a deployment that
                # opted in, the server decides.
                policy_profile = "governed"
            if (
                spec.name == "harness.start_convergence"
                and raw_arguments.get("session_id")
                and raw_arguments.get("mock_final_observation") is None
                and policy_profile != "governed"
            ):
                return self._error_response(
                    "harness.start_convergence with a live session requires workflow_profile=governed"
                )
            if spec.name.startswith("harness.") and self.harness_service is None:
                return self._error_response(
                    "harness service unavailable - check controller startup logs and HARNESS_* config"
                )
            arguments = spec.input_model.model_validate(raw_arguments)
            arguments = await self._resolve_implicit_session(spec, arguments)
            # Before the handler, for tools that read a session's records
            # without resolving the session itself (witness, audit, downloads).
            session_id = getattr(arguments, "session_id", None)
            # Controller-wide approvals are listed by their owner: their scope names no session.
            listing_controller = spec.name == "browser.list_approvals" and session_id == CONTROLLER_SCOPE
            if isinstance(session_id, str) and session_id and not listing_controller:
                await self.manager.ensure_session_accessible(session_id)
            approval = await self._require_governed_tool_approval(
                spec,
                arguments,
                workflow_profile=policy_profile,
                approval_id=policy_approval_id,
            )
            if approval is None:
                result = await spec.handler(arguments)
            else:
                # Only execute_action's block is a single action call; any other
                # handler may change the page itself, so its approval is never given back.
                async with held_for_execution(
                    self.manager.approvals, approval.id, may_give_back=spec.name == "browser.execute_action"
                ):
                    result = await spec.handler(arguments)
            result = shape_mcp_result(spec.name, result, detail=getattr(arguments, "detail", "compact"))
            try:
                result = json_safe(result)
                # From the result as json_safe left it (a Path is its text), and before it is encoded, so the text
                # and the structured result say the same.
                image, image_omitted = await self._inline_image(spec.name, result)
                if image_omitted is not None:
                    result = {**result, "image_omitted": image_omitted}
                text = json.dumps(result, ensure_ascii=False, allow_nan=False)
            except (TypeError, ValueError, RecursionError):
                # The handler has run: say so, rather than "Tool execution failed", which reads as nothing done.
                logger.exception("tool %s: result could not be encoded", payload.name)
                return self._error_response(
                    f"{payload.name} ran, but its result could not be encoded. Observe the page before acting again."
                )
            # The JSON stays the first block: clients (and the LangChain
            # adapter) read content[0].text as the result.
            content: list[McpToolCallContent | McpImageContent] = [McpToolCallContent(text=text)]
            if image is not None:
                content.append(image)
            return McpToolCallResponse(content=content, structuredContent=result, isError=False)
        except ApprovalRequiredError as exc:
            return self._detail_response(exc.payload)
        except BrowserActionError as exc:
            # Its details carry snapshots read from the page, which can hold a NaN.
            return self._detail_response(exc.payload)
        except ValidationError as exc:
            # Invalid tool arguments — report the field errors so the calling
            # agent can fix its call, instead of "Tool execution failed".
            details = "; ".join(
                f"{'.'.join(str(part) for part in err['loc'])}: {_error_text(err)}"
                if err.get("loc")
                else _error_text(err)
                for err in exc.errors()
            )
            return self._error_response(f"Invalid arguments for {payload.name}: {details}")
        except SessionNotFoundError as exc:
            return self._refusal_response(
                exc.message,
                {
                    "error": exc.message,
                    "code": exc.code,
                    **({"reason": exc.reason} if exc.reason else {}),
                    "session_id": exc.session_id,
                },
                exc,
            )
        except CronJobDisabledError as exc:
            # The agent can enable the job, or stop triggering it; a code tells it which refusal this is.
            message = error_text(exc.args[0]) if exc.args else "job is disabled"
            return self._refusal_response(message, {"error": message, "code": "cron_job_disabled"}, exc)
        except BrowserUnreachableError as exc:
            # Its message names the endpoint and Playwright's reason: the log has them (runtime.py), the caller not.
            return self._refusal_response(
                BROWSER_UNREACHABLE_DETAIL, {"error": BROWSER_UNREACHABLE_DETAIL, "code": BROWSER_UNREACHABLE}, exc
            )
        except (ValueError, KeyError, RuntimeError) as exc:
            # Handlers raise these with operator-facing messages ("Provide
            # source_selector or source_x/source_y", "Memory profile not found").
            # Surface them so the calling agent can self-correct, instead of
            # collapsing them into the opaque catch-all below.
            message = error_text(exc.args[0]) if exc.args else exc.__class__.__name__
            if isinstance(exc, KeyError) and (presented_as := self._presented_as(payload, message)):
                message = self._unknown_approval_message(spec, message, presented_as)
            elif isinstance(exc, KeyError):
                message = self._unknown_id_message(payload, message) or message
            return self._refusal_response(message, {"error": message}, exc)
        except FileNotFoundError as exc:
            # Lookups that miss raise FileNotFoundError with a message naming
            # what the caller asked for: an auth profile, an upload file. A
            # mistyped profile name reached agents as "Tool execution failed".
            # One raised by the OS carries an errno and a server path, so it
            # stays opaque, as with PermissionError below.
            if exc.errno is not None:
                logger.exception("tool %s failed", payload.name)
                return self._refusal_response("Tool execution failed", {"error": "Tool execution failed"}, exc)
            message = error_text(exc.args[0]) if exc.args else "Not found"
            return self._refusal_response(message, {"error": message, "code": "not_found"}, exc)
        except PermissionError as exc:
            # Policy refusals raise PermissionError with a reason for the caller:
            # a host outside ALLOWED_HOSTS, an approval not yet granted or not
            # matching the action, a path outside its root. They reached agents
            # as "Tool execution failed", so a blocked navigation and a retry
            # before the operator approved looked like crashes. An OS-level
            # PermissionError carries an errno and can name a server path; that
            # one stays opaque.
            if exc.errno is not None:
                logger.exception("tool %s failed", payload.name)
                return self._refusal_response("Tool execution failed", {"error": "Tool execution failed"}, exc)
            message = error_text(exc.args[0]) if exc.args else "Not permitted"
            # The approval guard's refusal keeps its own code (approval_suspended and the like), as the pipeline's does.
            code = exc.code if isinstance(exc, ApprovalRefusal) else "not_permitted"
            return self._refusal_response(message, {"error": message, "code": code}, exc)
        except PlaywrightError as exc:
            # The browser's answer about the caller's own page: a selector that
            # never appeared, an invalid selector, a script that threw. These
            # reached agents as "Tool execution failed", so a timeout looked
            # like a crash and an eval_js error could not be debugged.
            # Keep the reason; drop Playwright's call log and the stack frames of
            # its own evaluation wrapper, which say nothing about the page.
            message = error_text(exc).split("\nCall log:")[0]
            message = message.split("\n    at ")[0].strip()
            code = "timeout" if isinstance(exc, PlaywrightTimeoutError) else "browser_error"
            return self._refusal_response(message[:2000], {"error": message[:2000], "code": code}, exc)
        except Exception as exc:
            logger.exception("tool %s failed", payload.name)
            return self._refusal_response("Tool execution failed", {"error": "Tool execution failed"}, exc)

    async def _inline_image(self, tool_name: str, result: Any) -> tuple[McpImageContent | None, ImageOmitted | None]:
        """The result's screenshot as MCP image content, when the tool's job is to show the page, and otherwise why not.

        The image and None; None and a reason code when the result was to carry one and it was withheld; two Nones
        when it was not to carry one.
        """
        path_value = inline_screenshot_path(tool_name, result)
        if path_value is None:
            return None, None
        artifact_root = getattr(getattr(self.manager, "settings", None), "artifact_root", None)
        if not artifact_root:
            return None, "no_artifact_root"
        try:
            path = Path(path_value).resolve()
            # The path comes from the manager, but it is read back and sent to the
            # client, so it has to be a screenshot artifact and nothing else.
            if not path.is_relative_to(Path(artifact_root).resolve()):
                logger.warning("not inlining %s: outside the artifact root", path)
                return None, "outside_artifact_root"
            mime_type = _INLINE_IMAGE_TYPES.get(path.suffix.lower())
            if mime_type is None:
                return None, "unsupported_type"
            data = await asyncio.to_thread(_read_inline_image, path)
        except (OSError, ValueError) as exc:
            # A failure here is the image's, not the result's: the handler ran, and only the image is withheld.
            logger.debug("could not inline screenshot %s: %s", path_value, error_text_for_log(exc))
            return None, "unreadable"
        if data is None:
            return None, "too_large"
        return McpImageContent(data=base64.b64encode(data).decode("ascii"), mimeType=mime_type), None

    def _unknown_tool_message(self, name: str) -> str:
        """Point a mistyped or guessed tool name at the tool the caller meant."""
        # Cut, as an unknown MCP method is: the caller's own text, as long as the body.
        message = f"Unknown tool: {capped_for_log(name)}"
        served = list(self._registry.tools)
        # A client that rewrote the dot, or dropped the namespace.
        for candidate in (name.replace("_", ".", 1), f"browser.{name}"):
            if candidate in served:
                return f"{message}. Did you mean {candidate}?"
        # A browser action guessed as its own tool (browser.click, navigate, ...).
        action = name.rsplit(".", 1)[-1]
        if action in _ACTION_NAMES and "browser.execute_action" in served:
            return f"{message}. Actions go through browser.execute_action: action={{'action': '{action}', ...}}."
        close = difflib.get_close_matches(name, served, n=1, cutoff=0.8)
        if close:
            return f"{message}. Did you mean {close[0]}?"
        return message

    @staticmethod
    def _refusal_response(message: str, structured: dict[str, Any], exc: BaseException) -> McpToolCallResponse:
        """An error answer that also says what became of each approval given back with ``exc``.

        Only a BrowserActionError or an approval_required answer carried that,
        so an agent refused by a plain PermissionError (an inner approval that is
        not approved) was not told its governed approval was still approved.
        """
        notes = given_back_notes(exc)
        if notes:
            structured = {**structured, **notes}
            message = f"{message} ({notes['approval_given_back']['message']})"
        return McpToolCallResponse(
            content=[McpToolCallContent(text=message)], structuredContent=_json_safe_detail(structured), isError=True
        )

    @staticmethod
    def _detail_response(detail: dict[str, Any]) -> McpToolCallResponse:
        """An error answer whose text is its detail as JSON, encoded as strictly as a result."""
        structured = _json_safe_detail(detail)
        return McpToolCallResponse(
            content=[McpToolCallContent(text=json.dumps(structured, ensure_ascii=False, allow_nan=False))],
            structuredContent=structured,
            isError=True,
        )

    @staticmethod
    def _error_response(message: str) -> McpToolCallResponse:
        return McpToolCallResponse(
            content=[McpToolCallContent(text=message)],
            structuredContent={"error": message},
            isError=True,
        )

    async def _resolve_implicit_session(self, spec: Any, arguments: BaseModel) -> BaseModel:
        """Resolve an omitted session_id against the live session set.

        Exactly one live session → target it. None live → create one on demand,
        but only for observe/act tools (IMPLICIT_SESSION_CREATE_TOOLS). Anything
        ambiguous stays an explicit, actionable error rather than a guess.
        """
        if not isinstance(arguments, SessionIdInput) or arguments.session_id:
            return arguments
        # list_sessions() also returns persisted records of closed and
        # interrupted sessions. Counting those meant that after one session was
        # closed, an omitted session_id either targeted the closed session or
        # was reported "ambiguous" — with MAX_SESSIONS=1, every create → close →
        # create cycle broke the convenience for good. Only a live session can
        # be acted on, so only live sessions are candidates.
        sessions = await self._live_sessions()
        if not sessions and spec.name in IMPLICIT_SESSION_CREATE_TOOLS:
            # Only a create is serialized, and only among the callers it would leave a session to (one owner):
            # listed again under the lock, since a call that held it may have created one meanwhile. The key is the
            # token-verified operator; every caller without a token shares the None key. A token operator and an
            # unauthenticated caller therefore hold different locks and can each create a session when both see
            # none live. The token operator sees both sessions (its own and the unowned one), so its next
            # session-less call then answers ambiguous_session; the unauthenticated caller sees only the unowned one.
            async with self._implicit_session_locks.setdefault(verified_operator(), asyncio.Lock()):
                sessions = await self._live_sessions()
                if not sessions:
                    created = await self.manager.create_session()
                    return arguments.model_copy(update={"session_id": created["id"]})
        if len(sessions) == 1:
            return arguments.model_copy(update={"session_id": sessions[0]["id"]})
        if not sessions:
            raise BrowserActionError(
                f"{spec.name} needs a session and none are live{self._no_session_hint()}",
                code="no_session",
                action=spec.name,
            )
        ids = ", ".join(str(item.get("id")) for item in sessions)
        raise BrowserActionError(
            f"session_id is required when multiple sessions are live ({ids}).",
            code="ambiguous_session",
            action=spec.name,
        )

    async def _live_sessions(self) -> list[dict[str, Any]]:
        """The calling operator's live sessions (list_sessions shows each caller its own and unowned ones)."""
        return [item for item in await self.manager.list_sessions() if item.get("live") is True]

    def _no_session_hint(self) -> str:
        """How to get a session, naming only tools this controller serves (lean has no create_session)."""
        starter = next((name for name in SESSION_STARTER_TOOLS if name in self._tools), None)
        if "browser.create_session" in self._tools:
            if starter is None:
                return " — create one with browser.create_session."
            return (
                " — create one with browser.create_session (or call an observe/act tool, which creates one on demand)."
            )
        if starter is None:
            return "."
        return f" — call {starter}, which creates one on demand."

    @staticmethod
    def _tool_response_meta(
        *,
        existing: dict[str, Any] | None,
        tool: str,
        status: str,
        duration_seconds: float,
    ) -> dict[str, Any]:
        meta = dict(existing or {})
        meta.setdefault("tool", tool)
        meta.setdefault("status", status)
        meta.setdefault("latency_ms", round(duration_seconds * 1000, 2))
        return meta

    @staticmethod
    def _pop_policy_profile(spec: ToolSpec, raw_arguments: dict[str, Any]) -> str:
        """The call's profile, from policy_profile and workflow_profile: governed when either says governed.

        Fast when neither names one (None is unset). The two are one argument under two names, and a call that
        gives both need not agree with itself: read in order, policy_profile=fast hid workflow_profile=governed, and
        the call went without the approval one of its two arguments asked for.

        A tool the profile changes something for refuses anything else, in words that do not repeat what was sent:
        read as fast, a typo silently dropped the approval it asked for. Those are the governed tools (the cron job a
        governed caller creates stores it) and the two that queue an agent run or step, which a governed caller's
        profile forces governed (_call_tool). Any other tool ignores the argument.
        """
        policy_profile = raw_arguments.pop("policy_profile", None)
        workflow_profile = raw_arguments.get("workflow_profile")
        if spec.governed_kind is not None or spec.name in QUEUE_TOOLS:
            for value in (policy_profile, workflow_profile):
                if value is not None and value not in _WORKFLOW_PROFILES:
                    raise ValueError(f"workflow_profile must be one of: {', '.join(_WORKFLOW_PROFILES)}")
        if "governed" in (policy_profile, workflow_profile):
            profile = "governed"
        else:
            profile = str(policy_profile or workflow_profile or "fast")
        if "workflow_profile" not in spec.input_model.model_fields:
            raw_arguments.pop("workflow_profile", None)
        return profile

    @staticmethod
    def _pop_policy_approval_id(spec: ToolSpec, raw_arguments: dict[str, Any]) -> str | None:
        approval_id = raw_arguments.get("approval_id")
        if "approval_id" not in spec.input_model.model_fields:
            approval_id = raw_arguments.pop("approval_id", approval_id)
        governed_approval_id = raw_arguments.pop("governed_approval_id", None)
        return str(governed_approval_id or approval_id) if governed_approval_id or approval_id else None

    @staticmethod
    def _presented_as(payload: McpToolCallRequest, approval_id: str) -> list[str]:
        """The arguments in which a call presented ``approval_id``, as _pop_policy_approval_id reads them; often none.

        Compared stripped. A tool whose model strips its strings (the three that decide an approval) asks the store
        for the stripped id, and the store's KeyError names that one: compared with the id as it was sent, a pasted
        id with a line break after it was no id the call had presented.
        """
        arguments = payload.arguments if isinstance(payload.arguments, dict) else {}
        wanted = approval_id.strip()
        return [
            name
            for name in ("approval_id", "governed_approval_id")
            if (value := arguments.get(name)) and str(value).strip() == wanted
        ]

    @staticmethod
    def _unknown_id_message(payload: McpToolCallRequest, missing: str) -> str | None:
        """What a call is told of an agent job id or an auth profile name no record answers to, where it was told the
        id and nothing else; None for any other KeyError, which keeps its own text.

        ``missing`` is the KeyError's text, and the miss is the one meant only where that is the id the call sent in
        the tool's argument (UNKNOWN_ID_ANSWERS), compared stripped as _presented_as compares, since the auth profile
        store looks up the stripped name. A job the caller may not use raises the same KeyError as one that never
        was, so they read alike here, as on the REST routes. The id is cut as a session's is in the wording this
        matches (action_errors.SessionNotFoundError); the two input models bound it at 120 characters today.
        """
        argument, wording = UNKNOWN_ID_ANSWERS.get(payload.name, ("", ""))
        arguments = payload.arguments if isinstance(payload.arguments, dict) else {}
        sent = arguments.get(argument)
        if not isinstance(sent, str) or sent.strip() != missing.strip():
            return None
        return wording.format(capped_for_log(missing))

    def _unknown_approval_message(self, spec: ToolSpec, approval_id: str, presented_as: list[str]) -> str:
        """What a call is told of an approval id no record answers to, where it was told the id and nothing else.

        The store raises a KeyError naming the id for one it does not hold and for a record that no longer
        validates, and the manager the same for one the caller may not use, so they read alike here as they do on
        the REST routes (404). The first sentence is what the controller knows, and is true of each of them; it does
        not say the approval never existed, which it cannot know (the retention may have deleted it before it was
        turned off, or a backup was restored). The retention deletes a decided approval, so an agent that kept an old
        id meets this without having mistyped anything.

        The advice names the argument that held the id: a call can present one as governed_approval_id, and told to
        leave approval_id out it would send the unknown id again. A decision's own call has no other to repeat, and
        cannot know which argument the call that needed the approval used.
        """
        days = self.manager.settings.approval_retention_days
        named = " and ".join(presented_as)
        if spec.name in APPROVAL_DECISION_TOOLS:
            again = "To get a new approval, repeat the call that needed one without this approval id."
        else:
            again = f"Repeat the call without {named} to ask for a new approval."
        # The id quoted, and cut as an unknown MCP method is: governed_approval_id is read before any model bounds it,
        # so it is as long as the call.
        known = (
            f"Unknown approval {quoted_for_log(approval_id)} (presented as {named}): this controller holds no "
            "approval of that id that this call can use."
        )
        if days <= 0:
            return f"{known} {again}"
        return (
            f"{known} It may never have existed, or may have been deleted, as a decided approval can be once "
            f"APPROVAL_RETENTION_DAYS ({days:g}) have passed since its decision. {again}"
        )

    async def _require_governed_tool_approval(
        self,
        spec: ToolSpec,
        arguments: BaseModel,
        *,
        workflow_profile: str,
        approval_id: str | None,
    ):
        if workflow_profile != "governed" or spec.governed_kind is None:
            return None
        # No session_id: the approval goes in the controller-wide scope, so a
        # tool that names no session (delete_memory_profile, cdp_attach) is
        # governed as well; require_governed_approval takes None for that.
        session_id = getattr(arguments, "session_id", None) or None
        decision = getattr(arguments, "action", None)
        reason = None
        whole_arguments = None
        origin: ApprovalOrigin = "action"
        if not isinstance(decision, BrowserActionDecision):
            if approval_id:
                # Spending the approval it names: matched on the stand-in's text alone, so neither the
                # preview nor the kept arguments are built. Its digest dumps and hashes them all the
                # same, so off the event loop too.
                decision, reason = await asyncio.to_thread(self._governed_call_decision, spec, arguments)
            else:
                # Off the event loop, which serves every session: megabytes of arguments take seconds to
                # write out, and the preview and the digest dump and hash them whole again.
                def asked() -> tuple[str, tuple[BrowserActionDecision, str]]:
                    args = self._governed_call_args(arguments)
                    shown = self._governed_call_shown(spec, arguments, args=args)
                    whole = self._governed_call_arguments(spec, arguments, shown=shown)
                    sized = {"arguments_size": len(whole), "shown": shown, "args": args}
                    return whole, self._governed_call_decision(spec, arguments, **sized)

                whole_arguments, (decision, reason) = await asyncio.to_thread(asked)
            # Only here, where the stand-in is built: the same fields from a
            # caller are an action approval, which no tool call can spend.
            origin = "tool_call"
        elif decision.action == "upload":
            # Before the operator is asked, and before the approval is claimed:
            # a missing file would spend it on not_found. execute_decision checks
            # in this order for the runtime approval.
            session = await self.manager.get_session(session_id) if session_id else None
            await self.manager.uploads.safe_path(decision.file_path or "", session=session)
        return await self.manager.require_governed_approval(
            session_id,
            decision,
            approval_id=approval_id,
            reason=reason,
            origin=origin,
            arguments=whole_arguments,
        )

    @staticmethod
    def _governed_call_args(arguments: BaseModel) -> dict[str, Any]:
        """A governed call's arguments as one dump, which its preview and its digest read (neither changes it)."""
        return arguments.model_dump(mode="json", exclude={"session_id", "approval_id"}, exclude_none=True)

    @staticmethod
    def _governed_call_shown(
        spec: ToolSpec, arguments: BaseModel, *, args: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """A governed call's arguments as the operator is shown them, credentials left out (preview_arguments)."""
        return preview_arguments(spec.name, McpToolGateway._governed_call_args(arguments) if args is None else args)

    @staticmethod
    def _governed_call_arguments(spec: ToolSpec, arguments: BaseModel, *, shown: dict[str, Any] | None = None) -> str:
        """A governed call's whole arguments as the operator may view them: the preview's, uncut and indented.

        Credentials left out as in the preview (preview_arguments), and every
        character past ASCII written as its escape, so the text holds nothing
        hidden but the newlines of its indent.
        """
        shown = McpToolGateway._governed_call_shown(spec, arguments) if shown is None else shown
        return json.dumps(shown, sort_keys=True, indent=2, ensure_ascii=True)

    @staticmethod
    def _governed_call_decision(
        spec: ToolSpec,
        arguments: BaseModel,
        *,
        arguments_size: int | None = None,
        shown: dict[str, Any] | None = None,
        args: dict[str, Any] | None = None,
    ) -> tuple[BrowserActionDecision, str]:
        """Stand-in decision for approving a governed tool call that is not a browser action.

        An approval has to be for *this* call. The stand-in used to carry only the
        tool name, and approval matching ignores the reason, so one approval
        authorised any arguments: an operator approving browser.eval_js approved
        code they never saw, and it covered whatever expression came next. The
        canonical arguments are now hashed into ``text``, which matching compares,
        and previewed in the reason the operator reads. Credential-bearing fields
        are left out of the preview (approvals are stored and sent to webhooks);
        the hash still covers them, so the approval store keeps it only keyed
        (ApprovalStore._keyed): a short credential could be guessed against it.

        ``arguments_size`` is the length of the whole text View all shows
        (_governed_call_arguments), which a cut preview names: its own one-line
        form is shorter, and counting that gave one call two totals. Without it
        the reason names only the tool, for a caller that needs only ``text``.
        """
        args = McpToolGateway._governed_call_args(arguments) if args is None else args
        canonical = json.dumps(args, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        # surrogatepass: a value the tool's input does not type (harness.start_convergence's metadata) can hold a
        # lone surrogate, which UTF-8 refuses, and the caller was answered "utf-8". Any other text hashes as before.
        digest = hashlib.sha256(canonical.encode("utf-8", "surrogatepass")).hexdigest()
        reason = f"Approve {spec.name}"
        if arguments_size is not None:
            # Every character past ASCII as its \uXXXX escape: a homoglyph host, an invisible name or a
            # line separator that ends a // comment reads as itself, not as the character it imitates.
            # Cut before it is escaped: what is shown is all that needs escaping, and escaping
            # megabytes first blocked the event loop for tens of seconds.
            shown = McpToolGateway._governed_call_shown(spec, arguments) if shown is None else shown
            dumped = json.dumps(shown, sort_keys=True, ensure_ascii=True)
            preview = shown_code_points(_cut_between_characters(dumped, _APPROVAL_PREVIEW_CHARS))
            if len(dumped) > _APPROVAL_PREVIEW_CHARS:
                preview = f"{preview}… ({arguments_size} characters in all: View all shows them)"
            reason = f"{reason} with {preview}"
        decision = BrowserActionDecision(
            action="request_human_takeover",
            reason=reason[:1000],
            risk_category=spec.governed_kind if spec.governed_kind != "dynamic" else "write",
            text=f"{spec.name} sha256:{digest}",
        )
        return decision, reason

    async def _create_session(self, payload: McpCreateSessionInput) -> dict[str, Any]:
        created = await self.manager.create_session(
            name=payload.name,
            start_url=payload.start_url,
            storage_state_path=payload.storage_state_path,
            auth_profile=payload.auth_profile,
            memory_profile=payload.memory_profile,
            proxy_persona=payload.proxy_persona,
            request_proxy_server=None,
            request_proxy_username=None,
            request_proxy_password=None,
            user_agent=payload.user_agent,
            protection_mode=payload.protection_mode,
            totp_secret=payload.totp_secret,
            totp_hosts=payload.totp_hosts,
        )
        return created

    async def _list_sessions(self, _: EmptyInput) -> list[dict[str, Any]]:
        return await self.manager.list_sessions()

    async def _save_memory_profile(self, payload: SaveMemoryProfileInput) -> dict[str, Any]:
        if self.manager.memory is None:
            raise RuntimeError("Memory profiles are not enabled.")
        await self.manager.get_session(payload.session_id)
        profile = await self.manager.memory.save(
            payload.profile_name,
            goal_summary=payload.goal_summary,
            completed_steps=payload.completed_steps,
            discovered_selectors=payload.discovered_selectors,
            notes=payload.notes,
            metadata={"session_id": payload.session_id},
        )
        return profile.model_dump()

    async def _get_memory_profile(self, payload: GetMemoryProfileInput) -> dict[str, Any]:
        if self.manager.memory is None:
            raise RuntimeError("Memory profiles are not enabled.")
        profile = await self.manager.memory.get(payload.profile_name)
        if profile is None:
            raise KeyError(f"Memory profile not found: {quoted_for_log(payload.profile_name)}")
        return profile.model_dump()

    async def _list_memory_profiles(self, _: EmptyInput) -> list[dict[str, Any]]:
        if self.manager.memory is None:
            return []
        return await self.manager.memory.list()

    async def _delete_memory_profile(self, payload: DeleteMemoryProfileInput) -> dict[str, Any]:
        if self.manager.memory is None:
            raise RuntimeError("Memory profiles are not enabled.")
        deleted = await self.manager.memory.delete(payload.profile_name)
        return {"name": payload.profile_name, "deleted": deleted}

    async def _get_session(self, payload: SessionIdInput) -> dict[str, Any]:
        return await self.manager.get_session_record(payload.session_id)

    async def _observe(self, payload: ObserveInput) -> dict[str, Any]:
        return await self.manager.observe(payload.session_id, limit=payload.limit, preset=payload.preset)

    async def _screenshot(self, payload: ScreenshotInput) -> dict[str, Any]:
        return await self.manager.capture_screenshot(payload.session_id, label=payload.label)

    async def _get_console(self, payload: SessionTailInput) -> dict[str, Any]:
        return await self.manager.get_console_messages(payload.session_id, limit=payload.limit)

    async def _get_page_errors(self, payload: SessionTailInput) -> dict[str, Any]:
        return await self.manager.get_page_errors(payload.session_id, limit=payload.limit)

    async def _get_request_failures(self, payload: SessionTailInput) -> dict[str, Any]:
        return await self.manager.get_request_failures(payload.session_id, limit=payload.limit)

    async def _stop_trace(self, payload: SessionIdInput) -> dict[str, Any]:
        return await self.manager.stop_trace(payload.session_id)

    async def _list_auth_profiles(self, _: ListAuthProfilesInput) -> list[dict[str, Any]]:
        return await self.manager.list_auth_profiles()

    async def _get_auth_profile(self, payload: AuthProfileNameInput) -> dict[str, Any]:
        return await self.manager.get_auth_profile(payload.profile_name)

    async def _list_downloads(self, payload: ListDownloadsInput) -> list[dict[str, Any]]:
        return await self.manager.list_downloads(payload.session_id)

    async def _read_download(self, payload: ReadDownloadInput) -> dict[str, Any]:
        download = await self.manager.read_download_text(payload.session_id, payload.download_id)
        text = download.pop("text")
        return {
            "session_id": payload.session_id,
            **download,
            **_page_of(text, offset=payload.offset, max_chars=payload.max_chars),
        }

    async def _list_tabs(self, payload: ListTabsInput) -> list[dict[str, Any]]:
        return await self.manager.list_tabs(payload.session_id)

    async def _activate_tab(self, payload: TabActionInput) -> dict[str, Any]:
        return await self.manager.activate_tab(payload.session_id, payload.index)

    async def _close_tab(self, payload: TabActionInput) -> dict[str, Any]:
        return await self.manager.close_tab(payload.session_id, payload.index)

    async def _execute_action(self, payload: ExecuteActionInput) -> dict[str, Any]:
        return await self.manager.execute_decision(
            payload.session_id,
            payload.action,
            approval_id=payload.approval_id,
        )

    async def _save_auth_state(self, payload: SaveAuthStateInput) -> dict[str, Any]:
        return await self.manager.save_storage_state(payload.session_id, payload.path)

    async def _save_auth_profile(self, payload: SaveAuthProfileInput) -> dict[str, Any]:
        return await self.manager.save_auth_profile(payload.session_id, payload.profile_name)

    async def _takeover(self, payload: TakeoverInput) -> dict[str, Any]:
        return await self.manager.request_human_takeover(payload.session_id, payload.reason)

    async def _close_session(self, payload: SessionIdInput) -> dict[str, Any]:
        return await self.manager.close_session(payload.session_id)

    async def _list_approvals(self, payload: ListApprovalsInput) -> list[dict[str, Any]]:
        return await self.manager.list_approvals(status=payload.status, session_id=payload.session_id)

    async def _approve_approval(self, payload: ApprovalDecisionInput) -> dict[str, Any]:
        # The caller here is the agent whose action is waiting: approving it
        # would make the approval meaningless unless the deployment opted in.
        if not self.manager.settings.autonomous_approvals:
            raise PermissionError(
                "approvals come from an operator, in the dashboard or with POST /approvals/{id}/approve; "
                "set AUTONOMOUS_APPROVALS=true on the controller to let agents approve their own actions"
            )
        return await self.manager.approve(payload.approval_id, comment=payload.comment, decided_via="agent")

    async def _reject_approval(self, payload: ApprovalDecisionInput) -> dict[str, Any]:
        return await self.manager.reject(payload.approval_id, comment=payload.comment, decided_via="agent")

    async def _execute_approval(self, payload: ExecuteApprovalInput) -> dict[str, Any]:
        return await self.manager.execute_approval(payload.approval_id)

    async def _list_agent_jobs(self, payload: ListAgentJobsInput) -> list[dict[str, Any]]:
        return await self.job_queue.list_jobs(status=payload.status, session_id=payload.session_id)

    async def _get_agent_job(self, payload: AgentJobIdInput) -> dict[str, Any]:
        return await self.job_queue.get_job(payload.job_id)

    async def _resume_agent_job(self, payload: ResumeAgentJobInput) -> dict[str, Any]:
        return await self.job_queue.resume_job(payload.job_id, max_steps=payload.max_steps)

    async def _discard_agent_job(self, payload: AgentJobIdInput) -> dict[str, Any]:
        return await self.job_queue.discard_job(payload.job_id)

    async def _cancel_agent_job(self, payload: AgentJobIdInput) -> dict[str, Any]:
        return await self.job_queue.cancel_job(payload.job_id)

    async def _queue_agent_step(self, payload: QueueAgentStepInput) -> dict[str, Any]:
        await self.manager.get_session(payload.session_id)
        return await self.job_queue.enqueue_step(payload.session_id, payload.request)

    async def _queue_agent_run(self, payload: QueueAgentRunInput) -> dict[str, Any]:
        await self.manager.get_session(payload.session_id)
        return await self.job_queue.enqueue_run(payload.session_id, payload.request)

    async def _list_providers(self, _: EmptyInput) -> list[dict[str, Any]]:
        return [item.model_dump() for item in self.orchestrator.list_providers()]

    def _get_harness_service(self):
        if self.harness_service is not None:
            return self.harness_service
        raise RuntimeError("Harness service is not initialized")

    async def _harness_start_convergence(self, payload: HarnessStartConvergenceInput) -> dict[str, Any]:
        service = self._get_harness_service()
        use_live_session = payload.session_id is not None and payload.mock_final_observation is None
        record = await service.start_convergence(
            payload.contract,
            mock_final_observation=payload.mock_final_observation,
            orchestrator=self.orchestrator if use_live_session else None,
            session_id=payload.session_id,
            provider=payload.provider,
            max_attempts=payload.max_attempts,
        )
        return record.model_dump(mode="json")

    async def _harness_get_status(self, payload: HarnessGetStatusInput) -> dict[str, Any]:
        return self._get_harness_service().get_status(payload.run_id)

    async def _harness_get_trace(self, payload: HarnessGetTraceInput) -> dict[str, Any]:
        return self._get_harness_service().get_trace(payload.run_id, attempt_index=payload.attempt_index)

    async def _harness_list_runs(self, payload: HarnessListRunsInput) -> list[dict[str, Any]]:
        return self._get_harness_service().list_runs(status=payload.status, limit=payload.limit)

    async def _harness_list_candidates(self, _: EmptyInput) -> list[dict[str, Any]]:
        return self._get_harness_service().list_candidates()

    async def _harness_get_candidate(self, payload: HarnessSkillIdInput) -> dict[str, Any]:
        return self._get_harness_service().get_candidate(payload.skill_id)

    async def _harness_check_drift(self, payload: HarnessSkillIdInput) -> dict[str, Any]:
        return await self._get_harness_service().check_drift(payload.skill_id)

    async def _harness_check_all_drifts(self, _: EmptyInput) -> list[dict[str, Any]]:
        return await self._get_harness_service().check_all_drifts()

    async def _harness_graduate(self, payload: HarnessGraduateInput) -> dict[str, Any]:
        return self._get_harness_service().graduate(payload.run_id)

    async def _get_remote_access(self, payload: GetRemoteAccessInput) -> dict[str, Any]:
        if payload.session_id and payload.session_id not in self.manager.sessions:
            record = await self.manager.get_session_record(payload.session_id)
            return record["remote_access"]
        return self.manager.get_remote_access_info(payload.session_id)

    async def _readiness_check(self, payload: ReadinessCheckInput) -> dict[str, Any]:
        # The same report as GET /readiness, the pre-request gate's and the window-birth watcher's states included,
        # for the callers that route answers (routes/_utils.require_admin makes the same check).
        require_admin_operator(self.manager.settings)
        report = run_readiness_checks(
            self.manager.settings,
            mode=payload.mode,
            request_gates=self.manager.request_gates.status(),
            window_births=self.manager.window_births.status(),
            # A manager without a provisioner (an attach-only setup, a test stand-in) has no isolated browsers to report.
            browser_sandbox=browser_sandbox_status(
                self.manager.settings,
                getattr(self.manager, "runtime_provisioner", None),
                shared=getattr(getattr(self.manager, "runtime", None), "shared_sandbox", None),
            ),
            controller_user=controller_user_status(),
        )
        return report.to_dict()

    # ── Extended tool handlers ──────────────────────────────────────────────

    async def _get_network_log(self, payload: GetNetworkLogInput) -> dict[str, Any]:
        return await self.manager.get_network_log(
            payload.session_id,
            limit=payload.limit,
            method=payload.method,
            url_contains=payload.url_contains,
        )

    async def _verify_witness(self, payload: VerifyWitnessInput) -> dict[str, Any]:
        return await self.manager.verify_witness_chain(payload.session_id)

    async def _export_witness_bundle(self, payload: VerifyWitnessInput) -> dict[str, Any]:
        return await self.manager.export_witness_bundle(payload.session_id)

    async def _fork_session(self, payload: ForkSessionInput) -> dict[str, Any]:
        return await self.manager.fork_session(
            payload.session_id,
            name=payload.name,
            start_url=payload.start_url,
            proxy_persona=payload.proxy_persona,
            user_agent=payload.user_agent,
            protection_mode=payload.protection_mode,
        )

    async def _eval_js(self, payload: EvalJsInput) -> dict[str, Any]:
        session = await self.manager.get_session(payload.session_id)
        # Each page tool reads under the session lock, checked before and after (locked_read).
        timeout = (payload.timeout_ms or EVAL_JS_DEFAULT_TIMEOUT_MS) / 1000
        async with locked_read(self.manager, session):
            try:
                # In the page's own world, unlike the read tools (NAV-12): an expression is there to read its JS state.
                result = await asyncio.wait_for(session.page.evaluate(payload.expression), timeout=timeout)
            except TimeoutError:
                # Giving up does not stop the page's script: the renderer keeps running it.
                raise RuntimeError(
                    f"The expression did not finish within {timeout:g} seconds; it may still be running in the page."
                ) from None
        return {"session_id": payload.session_id, "result": result}

    async def _wait_for_selector(self, payload: WaitForSelectorInput) -> dict[str, Any]:
        session = await self.manager.get_session(payload.session_id)
        refuse_selector_hint(payload.selector, action="wait_for_selector")
        # Not under the session lock: the wait lasts up to its timeout, and holding the lock stalled
        # every action on the session meanwhile, the click that makes the element appear among them.
        # The page is captured before the wait and checked after it, so one that moved is refused.
        read = start_read(self.manager, session)
        deadline = time.monotonic() + payload.timeout_ms / 1000
        try:
            # Bounded by its own timeout_ms.
            await read.page.wait_for_selector(
                payload.selector,
                timeout=payload.timeout_ms,
                state=payload.state,
            )
        except Exception:
            # Judged here, refused below: waiting in this block kept Playwright's error, whose call log
            # can quote the refused page's markup, as the context of the refusal and of a cancel.
            if not read.moved():
                raise
        else:
            if not read.moved():
                return {"session_id": payload.session_id, "selector": payload.selector, "state": payload.state}
        await _refuse_moved_at(deadline + MOVED_PAD_SECONDS)

    async def _read_in_world(self, page: Any, script: str, *arg: Any) -> Any:
        """``script`` run in the controller's isolated world on ``page`` (NAV-12), within a page read's deadlines."""
        return await bounded(
            self.manager.element_ids.evaluate(
                page, script, *arg, timeout_ms=PAGE_READ_WORLD_TIMEOUT_MS, setup_timeout_ms=PAGE_READ_SETUP_TIMEOUT_MS
            )
        )

    async def _get_html(self, payload: GetPageHtmlInput) -> dict[str, Any]:
        # Bounded and paged: a page's serialized DOM is routinely megabytes, and
        # returned whole it overran the context of the model that asked for it.
        session = await self.manager.get_session(payload.session_id)
        async with locked_read(self.manager, session):
            if payload.text_only:
                # In the controller's isolated world, as the observation's scripts run (NAV-12): in the page's own,
                # a page that replaced the innerText getter gave this its own text.
                content = await self._read_in_world(session.page, PAGE_TEXT_SCRIPT)
                kind = "text"
            else:
                content = await bounded(session.page.content())
                kind = "html"
            # The DOM is returned as it is; on Chrome's error page for a navigation the gate stopped, the
            # controller says what was stopped next to it.
            gates = getattr(self.manager, "request_gates", None)
            block = await gates.error_page_block(getattr(session, "browser", None), session.page) if gates else None
        return {
            "session_id": payload.session_id,
            "type": kind,
            **_page_of(content, offset=payload.offset, max_chars=payload.max_chars),
            **({"blocked_navigation": block_summary(block)} if block is not None else {}),
        }

    async def _find_elements(self, payload: FindElementsInput) -> dict[str, Any]:
        session = await self.manager.get_session(payload.session_id)
        if payload.query is None:
            refuse_selector_hint(payload.selector, action="find_elements")
        async with locked_read(self.manager, session):
            return await self._find_elements_read(session, payload)

    async def _find_elements_read(self, session: Any, payload: FindElementsInput) -> dict[str, Any]:
        # Both modes run in the controller's isolated world, as the observation's scripts do (NAV-12): in the page's
        # own, a page that replaced a built-in or a DOM method saw the query or the selector and chose the results.
        # eval_js still runs in the page's world, as its expressions are there to read the page's own JS state.
        element_ids = self.manager.element_ids
        if payload.query is not None:
            evaluate = element_ids.evaluate(
                session.page,
                FIND_ELEMENTS_TEXT_SCRIPT,
                [payload.query, payload.regex, payload.context, payload.limit],
                # The world's own deadline must not cut this off before the timeout below says why.
                timeout_ms=int((FIND_ELEMENTS_QUERY_TIMEOUT_SECONDS + WORLD_PAD_SECONDS) * 1000),
                setup_timeout_ms=FIND_ELEMENTS_QUERY_SETUP_TIMEOUT_MS,
            )
            try:
                elements = await asyncio.wait_for(evaluate, timeout=FIND_ELEMENTS_QUERY_TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                raise BrowserActionError(
                    f"find_elements query timed out after "
                    f"{FIND_ELEMENTS_QUERY_TIMEOUT_SECONDS:g}s — the pattern may "
                    "backtrack catastrophically on this page's text",
                    code="query_timeout",
                    action="find_elements",
                ) from None
            if isinstance(elements, dict) and "__invalid_regex" in elements:
                raise BrowserActionError(
                    f"Invalid regular expression: {elements['__invalid_regex']}",
                    code="invalid_regex",
                    action="find_elements",
                )
            elements = cap_found_elements(elements, payload.context)
            return {"session_id": payload.session_id, "query": payload.query, "elements": elements}

        elements = await self._read_in_world(
            session.page, FIND_ELEMENTS_SELECTOR_SCRIPT, [payload.selector, payload.limit]
        )
        if isinstance(elements, dict) and "__invalid_selector" in elements:
            raise BrowserActionError(
                f"Invalid selector: {elements['__invalid_selector']}",
                code="invalid_selector",
                action="find_elements",
            )
        elements = cap_found_elements(elements, 0)
        return {"session_id": payload.session_id, "selector": payload.selector, "elements": elements}

    async def _drag_drop(self, payload: DragDropInput) -> dict[str, Any]:
        return await drag_drop(self.manager, payload)

    async def _set_viewport(self, payload: SetViewportInput) -> dict[str, Any]:
        session = await self.manager.get_session(payload.session_id)
        size = {"width": payload.width, "height": payload.height}
        async with recorded_write(self.manager, session, "browser.set_viewport", size) as write:
            # Under the session lock and bounded, as a storage write: a viewport change cannot land under another
            # call's coordinates, and a hung renderer cannot hold the call.
            async with locked_read(self.manager, session):
                write.reached_page = True
                await bounded(session.page.set_viewport_size(size))
        return {"session_id": payload.session_id, "width": payload.width, "height": payload.height}

    async def _get_cookies(self, payload: GetCookiesInput) -> dict[str, Any]:
        session = await self.manager.get_session(payload.session_id)
        urls = payload.urls
        if urls:
            # Nothing is answered for a URL the list refuses. With none left, nothing at all:
            # cookies(urls=[]) would return every cookie.
            urls = [url for url in urls if not self.manager._url_off_list(url)]
            if not urls:
                return {"session_id": payload.session_id, "cookies": []}
        cookies = await session.context.cookies(urls=urls)
        # A page on a host ALLOWED_HOSTS refuses sets cookies before it is blanked, and the
        # context keeps them: a cookie is returned only when a host the list allows would
        # receive it.
        allowed = [
            c
            for c in cookies
            if not self.manager._cookie_off_list(c["domain"])
            and not self.manager._partition_off_list(c.get("partitionKey"))
        ]
        return {"session_id": payload.session_id, "cookies": allowed}

    async def _set_cookies(self, payload: SetCookiesInput) -> dict[str, Any]:
        session = await self.manager.get_session(payload.session_id)
        digest = {"cookies": [cookie_digest(cookie) for cookie in payload.cookies]}
        async with recorded_write(
            self.manager, session, "browser.set_cookies", digest, risk_category="account_change"
        ) as write:
            # Cookies are scoped to a site, so ALLOWED_HOSTS has to cover the site
            # each one is for: otherwise a caller confined to one host plants a
            # session cookie on another. All are checked before any is added.
            for cookie in payload.cookies:
                url = str(cookie.get("url") or "").strip()
                domain = str(cookie.get("domain") or "").strip()
                if url:
                    self.manager._assert_url_allowed(url)
                if domain:
                    self.manager._assert_url_allowed(f"https://{domain.lstrip('.')}/")
            tool_call_effect_started()
            write.reached_page = True
            await session.context.add_cookies(payload.cookies)
        return {"session_id": payload.session_id, "set": len(payload.cookies)}

    async def _get_local_storage(self, payload: GetStorageInput) -> dict[str, Any]:
        if payload.storage_type not in {"local", "session"}:
            raise ValueError(f"Invalid storage_type: {payload.storage_type!r}")
        session = await self.manager.get_session(payload.session_id)
        key = payload.key or None
        async with locked_read(self.manager, session):
            # In the controller's isolated world, as the other page reads run (NAV-12): in the page's own, a page that
            # replaced Storage.prototype.getItem answered with what it chose, 20 million characters in a probe. The
            # script bounds the answer to MAX_TOOL_RESULT_CHARS, keys and values together (STORAGE_READ_SCRIPT).
            read = await self._read_in_world(
                session.page,
                STORAGE_READ_SCRIPT,
                [payload.storage_type, key, MAX_TOOL_RESULT_CHARS, STORAGE_ENTRY_OVERHEAD_CHARS],
            )
            if "__storage_error" in read:
                # Raised as the read in the page's world raised it: the caller gets the browser's words, browser_error.
                raise PlaywrightError(read["__storage_error"])
        entries, truncated = read["entries"], read["truncated"]
        if key is not None:
            value = entries[0][1] if entries else None
            return {"session_id": payload.session_id, "key": key, "value": value, "truncated": truncated}
        return {"session_id": payload.session_id, "storage": dict(entries), "truncated": truncated}

    async def _set_local_storage(self, payload: SetStorageInput) -> dict[str, Any]:
        if payload.storage_type not in {"local", "session"}:
            raise ValueError(f"Invalid storage_type: {payload.storage_type!r}")
        session = await self.manager.get_session(payload.session_id)
        script = f"([k, v]) => window.{payload.storage_type}Storage.setItem(k, v)"
        digest = {"storage_type": payload.storage_type, "key": payload.key}
        async with recorded_write(
            self.manager, session, "browser.set_local_storage", digest, risk_category="account_change"
        ) as write:
            # Refused before the write, and after it if the page moved meanwhile: the
            # value may then be in a refused page's storage.
            async with locked_read(self.manager, session):
                write.reached_page = True
                await bounded(session.page.evaluate(script, [payload.key, payload.value]))
        return {"session_id": payload.session_id, "key": payload.key, "set": True}

    async def _export_script(self, payload: ExportScriptInput) -> dict[str, Any]:
        from ..playwright_export import export_session_script

        # The record, not the live session: a finished session can be exported.
        await self.manager.get_session_record(payload.session_id)
        return await export_session_script(
            payload.session_id,
            self.manager.audit,
            viewport_w=self.manager.settings.default_viewport_width,
            viewport_h=self.manager.settings.default_viewport_height,
        )

    async def _cdp_attach(self, payload: CdpAttachInput) -> dict[str, Any]:
        return await self.manager.cdp_attach(payload.cdp_url)

    async def _find_by_vision(self, payload: VisionFindInput) -> dict[str, Any]:
        if self.vision_targeter is None:
            raise RuntimeError("Vision targeting is not available — set ANTHROPIC_API_KEY to enable it.")
        session = await self.manager.get_session(payload.session_id)
        if payload.take_screenshot:
            screenshot = await self.manager.capture_screenshot(payload.session_id, label="vision")
            screenshot_path = screenshot["screenshot_path"]
        else:
            # The last screenshot a checked read returned, not the newest PNG on disk.
            screenshot = checked_screenshot(session)
            if screenshot is None:
                raise RuntimeError("No screenshots available — take one first")
            screenshot_path = screenshot["path"]

        result = await self.vision_targeter.find_element(screenshot_path, payload.description)
        return {"session_id": payload.session_id, **result}

    async def _share_session(self, payload: ShareSessionInput) -> dict[str, Any]:
        if self.share_manager is None:
            raise RuntimeError("Session sharing is not configured")
        await self.manager.get_session(payload.session_id)  # verify session exists
        # None: the deployment's default (SHARE_TOKEN_TTL_MINUTES).
        return await mint_share_token(
            self.share_manager, self.manager.audit, payload.session_id, ttl_minutes=payload.ttl_minutes
        )

    async def _revoke_session_share(self, payload: RevokeSessionShareInput) -> dict[str, Any]:
        if self.share_manager is None:
            raise RuntimeError("Session sharing is not configured")
        await ensure_links_revocable(self.manager, payload.session_id)
        return await revoke_share_links(self.share_manager, self.manager.audit, payload.session_id)

    async def _enable_shadow_browse(self, payload: ShadowBrowseInput) -> dict[str, Any]:
        return await self.manager.enable_shadow_browse(payload.session_id)

    # The proxy persona tools are the /proxy-personas routes' operations, for the callers those routes answer: each
    # makes the check their dependency makes (routes/_utils.require_admin) before it reads or changes the store.

    async def _list_proxy_personas(self, _: EmptyInput) -> list[dict[str, Any]]:
        require_admin_operator(self.manager.settings)
        if self.proxy_store is None:
            return []
        return self.proxy_store.list_personas()

    async def _create_proxy_persona(self, payload: CreateProxyPersonaInput) -> dict[str, Any]:
        require_admin_operator(self.manager.settings)
        if self.proxy_store is None:
            raise RuntimeError("No PROXY_PERSONA_FILE configured")
        return self.proxy_store.set_persona(
            payload.name,
            server=payload.server,
            username=payload.username,
            password=payload.password,
            description=payload.description,
        )

    async def _delete_proxy_persona(self, payload: ProxyPersonaNameInput) -> dict[str, Any]:
        require_admin_operator(self.manager.settings)
        if self.proxy_store is None:
            raise RuntimeError("No PROXY_PERSONA_FILE configured")
        deleted = self.proxy_store.delete_persona(payload.name)
        return {"name": payload.name, "deleted": deleted}

    async def _list_cron_jobs(self, _: EmptyInput) -> list[dict[str, Any]]:
        if self.cron_service is None:
            return []
        return await self.cron_service.list_jobs()

    async def _create_cron_job(self, payload: CreateCronJobInput) -> dict[str, Any]:
        if self.cron_service is None:
            raise RuntimeError("Cron service not initialized")
        return await self.cron_service.create_job(
            name=payload.name,
            goal=payload.goal,
            provider=payload.provider,
            schedule=payload.schedule,
            start_url=payload.start_url,
            auth_profile=payload.auth_profile,
            proxy_persona=payload.proxy_persona,
            max_steps=payload.max_steps,
            enabled=payload.enabled,
            webhook_enabled=payload.webhook_enabled,
            workflow_profile=payload.workflow_profile,
        )

    async def _delete_cron_job(self, payload: CronJobIdInput) -> dict[str, Any]:
        if self.cron_service is None:
            raise RuntimeError("Cron service not initialized")
        deleted = await self.cron_service.delete_job(payload.job_id)
        return {"job_id": payload.job_id, "deleted": deleted}

    async def _rotate_cron_webhook_key(self, payload: CronJobIdInput) -> dict[str, Any]:
        if self.cron_service is None:
            raise RuntimeError("Cron service not initialized")
        return await self.cron_service.rotate_webhook_key(payload.job_id)

    async def _revoke_cron_webhook_key(self, payload: CronJobIdInput) -> dict[str, Any]:
        if self.cron_service is None:
            raise RuntimeError("Cron service not initialized")
        return await self.cron_service.revoke_webhook_key(payload.job_id)

    async def _trigger_cron_job(self, payload: CronJobIdInput) -> dict[str, Any]:
        if self.cron_service is None:
            raise RuntimeError("Cron service not initialized")
        return await self.cron_service.trigger_job(payload.job_id)

    async def _pii_scrubber_status(self, _: EmptyInput) -> dict[str, Any]:
        return self.manager.get_pii_scrubber_status()


async def _refuse_moved_at(deadline: float) -> None:
    """Refuse a wait whose page moved at ``deadline`` (time.monotonic()): its timeout plus MOVED_PAD_SECONDS.

    Refused at once, the answer came right after the selector matched on the refused document and at the
    timeout when it did not, so its latency told whether it matched there. The session lock is not held
    by the wait, so only its caller waits. Called outside the wait's except block, so neither the
    refusal nor a cancel meanwhile carries the wait's own error, which can quote the page's text.
    """
    while (remaining := deadline - time.monotonic()) > 0:
        await asyncio.sleep(remaining)
    raise PermissionError(MOVED_DETAIL) from None
