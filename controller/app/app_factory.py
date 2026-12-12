from __future__ import annotations

import errno
import logging
import os
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import anyio.to_thread
from fastapi import Depends, FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.types import Scope

from .agent_jobs import AgentJobQueue
from .auth_policy import credential_names_operator, has_named_credentials
from .browser_manager import BrowserManager
from .config import Settings
from .cron_service import CronService
from .docs_pages import install_docs_pages
from .maintenance import MaintenanceService
from .mcp_transport import McpHttpTransport
from .metrics import MetricsRecorder
from .orchestrator import BrowserOrchestrator
from .provider_registry import ProviderRegistry
from .proxy_personas import ProxyPersonaStore
from .rate_limits import SlidingWindowRateLimiter
from .routes._utils import require_session_access
from .routes.system import create_system_router
from .safe_json_response import SafeJSONResponse
from .session_ownership import may_use
from .session_share import SessionShareManager
from .tool_gateway import McpToolGateway
from .utils import error_text_for_log, quoted_for_log
from .vision_target import VisionTargeter

logger = logging.getLogger(__name__)

LifespanFactory = Callable[[FastAPI], AbstractAsyncContextManager[None] | AsyncIterator[None]]


@dataclass(slots=True)
class ControllerServices:
    settings: Settings
    proxy_store: ProxyPersonaStore
    manager: BrowserManager
    providers: ProviderRegistry
    orchestrator: BrowserOrchestrator
    job_queue: AgentJobQueue
    cron_service: CronService
    share_manager: SessionShareManager
    vision_targeter: VisionTargeter
    tool_gateway: McpToolGateway
    rate_limiter: SlidingWindowRateLimiter | None
    metrics: MetricsRecorder
    maintenance: MaintenanceService
    mcp_transport: McpHttpTransport


def build_controller_services(settings: Settings, *, version: str) -> ControllerServices:
    proxy_store = ProxyPersonaStore(settings.proxy_persona_file, allowed_proxy_hosts=settings.allowed_proxy_hosts)
    manager = BrowserManager(settings, proxy_store=proxy_store)
    providers = ProviderRegistry(settings)
    orchestrator = BrowserOrchestrator(manager, providers)
    job_queue = AgentJobQueue(
        orchestrator=orchestrator,
        store_root=settings.job_store_root,
        session_accessible=manager.session_accessible,
        worker_count=settings.agent_job_worker_count,
        audit_store=manager.audit,
        operator_configured=lambda operator_id: credential_names_operator(settings, operator_id),
    )
    cron_service = CronService(
        store_path=settings.cron_store_path,
        max_jobs=settings.cron_max_jobs,
        job_queue=job_queue,
        manager=manager,
        timezone=settings.cron_timezone,
    )
    share_manager = SessionShareManager(
        secret=settings.share_token_secret,
        ttl_minutes=settings.share_token_ttl_minutes,
        revocations_path=settings.share_revocation_store_path,
    )
    vision_targeter = VisionTargeter.from_settings(settings)
    metrics = MetricsRecorder(enabled=settings.metrics_enabled)
    tool_gateway = McpToolGateway(
        manager=manager,
        orchestrator=orchestrator,
        job_queue=job_queue,
        tool_profile=settings.mcp_tool_profile,
        tool_packs=settings.mcp_tool_packs,
        cron_service=cron_service,
        share_manager=share_manager,
        proxy_store=proxy_store,
        vision_targeter=vision_targeter,
        metrics=metrics,
    )
    rate_limiter = (
        SlidingWindowRateLimiter(
            limit=settings.request_rate_limit_requests,
            window_seconds=settings.request_rate_limit_window_seconds,
            max_buckets=settings.request_rate_limit_max_buckets,
        )
        if settings.request_rate_limit_enabled
        else None
    )
    maintenance = MaintenanceService(
        settings, session_provider=lambda: manager.sessions.values(), approval_store=manager.approvals
    )
    mcp_transport = McpHttpTransport(
        tool_gateway=tool_gateway,
        server_name="auto-browser",
        server_title="Auto Browser MCP",
        server_version=version,
        allowed_origins=settings.mcp_allowed_origin_list,
        session_store_path=settings.mcp_session_store_path,
        manager=manager,
    )
    return ControllerServices(
        settings=settings,
        proxy_store=proxy_store,
        manager=manager,
        providers=providers,
        orchestrator=orchestrator,
        job_queue=job_queue,
        cron_service=cron_service,
        share_manager=share_manager,
        vision_targeter=vision_targeter,
        tool_gateway=tool_gateway,
        rate_limiter=rate_limiter,
        metrics=metrics,
        maintenance=maintenance,
        mcp_transport=mcp_transport,
    )


class SessionArtifactFiles(StaticFiles):
    """/artifacts/<session id>/..., served to whoever may use that session.

    A mount is outside the routes' dependencies, and an artifact path names its
    session, so screenshots, traces and downloads of another operator's session
    were one guessed path away (trace.zip always has the same name).

    The session is the first component of the file the path RESOLVES to, never of
    the path as typed: a leading "../" survives Starlette's normalisation, so
    "/artifacts/%2e%2e/artifacts/<session>/trace.zip" typed the session ".." (which
    nobody owns) and still reached <session>'s file.
    """

    def __init__(self, *, directory: str, manager: BrowserManager, require_known_session: bool = False) -> None:
        super().__init__(directory=directory)
        self.manager = manager
        self.require_known_session = require_known_session

    async def get_response(self, path: str, scope: Scope) -> Response:
        # The lookup is blocking file I/O, so it runs in a thread, and its errors are mapped here
        # because this runs ahead of the parent's own lookup, which is where Starlette maps them.
        try:
            session_id = await anyio.to_thread.run_sync(self._session_of, path)
        except ValueError:
            raise HTTPException(status_code=404) from None  # a null byte or other character no path holds
        except OSError as exc:
            if exc.errno != errno.ENAMETOOLONG:  # a name that long is the client's doing, not worth a log line
                # The path is the client's, and Windows says EINVAL (not ENAMETOOLONG) for a name it
                # cannot parse and puts that name in the error too, in quotes: quote and cut both, or one
                # request writes a log line as long as the request line allows (cut unquoted, the error's
                # own quote was cut with it, and the cut mark read as the name's last characters).
                logger.warning("artifact lookup failed for %s: %s", quoted_for_log(path), error_text_for_log(exc))
            raise HTTPException(status_code=404) from None
        # A path that resolves to nothing is the parent's 404, so nothing is leaked.
        if session_id is not None and not await self._may_serve(session_id):
            raise HTTPException(status_code=404)
        return await super().get_response(path, scope)

    async def _may_serve(self, session_id: str) -> bool:
        if not self.require_known_session:
            return not session_id or may_use(await self.manager.session_owner(session_id))
        # With named credentials, a first component that is not a session with a record (a file in
        # the artifact root, a directory whose record is gone) has no owner to check, so no one gets it.
        known, owner = await self.manager.session_owner_lookup(session_id)
        return known and may_use(owner)

    def _session_of(self, path: str) -> str | None:
        """The session the path's file belongs to; "" for a file outside any session directory;
        None when the path reaches nothing."""
        full_path, stat_result = self.lookup_path(path)
        if stat_result is None:
            return None
        return self._resolved_session_id(full_path)

    def _resolved_session_id(self, full_path: str) -> str:
        root = Path(os.path.realpath(self.directory))
        try:
            relative = Path(os.path.realpath(full_path)).relative_to(root)
        except ValueError:
            # lookup_path already refuses anything outside the root; fail closed regardless.
            raise HTTPException(status_code=404) from None
        return relative.parts[0] if relative.parts else ""


def _declare_bearer_auth(application: FastAPI) -> None:
    """Declare the bearer token in the OpenAPI schema, for every operation.

    /docs is served without a token (a browser cannot send one), and Swagger's
    Authorize button only appears, and only sends the token with "Try it out",
    when the schema declares a scheme. The middleware does the enforcing; this
    changes nothing a request is allowed to do.
    """

    def openapi() -> dict[str, Any]:
        if application.openapi_schema is None:
            schema = FastAPI.openapi(application)  # builds and caches application.openapi_schema
            schema.setdefault("components", {}).setdefault("securitySchemes", {})["bearerAuth"] = {
                "type": "http",
                "scheme": "bearer",
            }
            schema["security"] = [{"bearerAuth": []}]
        return application.openapi_schema

    application.openapi = openapi  # type: ignore[method-assign]


def create_controller_app(
    *,
    services: ControllerServices,
    version: str,
    lifespan: LifespanFactory,
) -> FastAPI:
    application = FastAPI(
        title="Auto Browser Controller",
        version=version,
        lifespan=lifespan,
        summary="Visual Auto Browser control plane for LLM workflows.",
        # Page text reaches every route's answer: a lone surrogate must not turn one into a 500 (safe_json_response).
        # Naming a class also takes typed routes off FastAPI's direct JSON path, which raises on one too. That path
        # wrote a model's NaN or infinity as null, where json.dumps raises on one: the class answers null for it too.
        default_response_class=SafeJSONResponse,
        dependencies=[Depends(require_session_access)],
        # Served by install_docs_pages, with pinned, integrity-checked assets.
        docs_url=None,
        redoc_url=None,
    )
    _declare_bearer_auth(application)
    install_docs_pages(application)

    application.state.browser_manager = services.manager
    application.state.tool_gateway = services.tool_gateway
    application.state.settings = services.settings

    application.mount(
        "/artifacts",
        SessionArtifactFiles(
            directory=services.settings.artifact_root,
            manager=services.manager,
            require_known_session=has_named_credentials(services.settings),
        ),
        name="artifacts",
    )
    application.include_router(
        create_system_router(
            settings=services.settings,
            manager=services.manager,
            metrics=services.metrics,
            maintenance=services.maintenance,
            orchestrator=services.orchestrator,
            version=version,
        ),
        tags=["system"],
    )

    from .routes.extensions import register_all_routers

    register_all_routers(application)

    return application
