import logging
import math
import os
import posixpath
import re
import string
from functools import lru_cache
from pathlib import PurePosixPath
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import AliasChoices, Field, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .browser_sandbox import SECCOMP_PROFILE_PATH
from .session_share import SHARE_TOKEN_MAX_TTL_SECONDS
from .utils import error_text, quoted_for_log

logger = logging.getLogger(__name__)

# The one place the Anthropic API base is written. It ends in /v1: every caller appends "/messages".
ANTHROPIC_DEFAULT_BASE_URL = "https://api.anthropic.com/v1"

# Legacy boolean true spellings accepted by Pydantic's bool parser for retired boolean settings.
_RETIRED_TRUE_VALUES = frozenset({"1", "on", "t", "true", "y", "yes"})
# Allowed shape for AGENT_IDENTITY when identifying automated clients via User-Agent.
AGENT_IDENTITY_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

# The largest MESH_TIMESTAMP_WINDOW, in seconds. A nonce is kept for up to two windows, so at the default request rate
# limit one address can hold about four times the window in seconds of them: about 1,000 here, one peer's share of the
# 10,000-nonce replay cache, and that only for a peer stamping its envelopes a full window ahead of this node's clock
# (one whose clock agrees holds about half). A wider window also keeps a captured envelope replayable longer to a
# controller restarted with its clock set back, and lengthens the refusals after each start (docs/mesh.md).
MESH_TIMESTAMP_WINDOW_MAX_SECONDS = 250.0
# How long one OCR run may take before pytesseract kills tesseract (ACT-27): OCR runs under the session lock, for an
# observation and, with screenshots redacted, before and after every action.
OCR_TIMEOUT_SECONDS = 20.0
# The controller's data directory, as the image and compose have it: what the CLI sandbox closes (app/cli_sandbox.py).
CLI_SANDBOX_PROTECTED_ROOT = "/data"


class Settings(BaseSettings):
    app_env: str = Field("development", validation_alias=AliasChoices("APP_ENV", "ENVIRONMENT"))
    # repr=False and exclude=True: a loopback controller now writes its generated token
    # here, so neither a logged Settings nor model_dump() may carry it.
    api_bearer_token: str | None = Field(None, alias="API_BEARER_TOKEN", repr=False, exclude=True)
    # Named credentials: `alice:token-a,bob:token-b`. A request authenticating
    # against one of these has a *verified* operator identity, as opposed to the
    # self-asserted X-Operator-Id header. The shared API_BEARER_TOKEN above
    # still works and still leaves identity unverified.
    api_bearer_tokens: str = Field("", alias="API_BEARER_TOKENS", repr=False, exclude=True)
    # Operator ids, comma-separated, of the named credentials above that may use the surfaces no operator owns:
    # the maintenance sweep and its status, the readiness report, the proxy persona routes and tools, the mesh
    # peer list and the agent pause routes, over REST and MCP alike. Empty leaves them to every credential. See
    # app/admin_operators.py.
    api_admin_operators: str = Field("", alias="API_ADMIN_OPERATORS")
    # Where the controller keeps its own token when neither setting above is set.
    # A loopback controller generates one here on first start and demands it, and
    # a token placed here is used in any scope. Compose pins it to /data/api-token,
    # which is ./data/api-token on the host, where clients read it from.
    # See app/api_token.py.
    api_token_file: str = Field("/data/api-token", alias="API_TOKEN_FILE")
    # The person's second secret: GET /sessions/{session_id}/takeover-link, which returns an isolated session's
    # noVNC password, also demands it in X-Takeover-Token. Agents hold the bearer token, never this one. Set, it is
    # used and the file is ignored; unset, the controller reads it from TAKEOVER_TOKEN_FILE or generates one there
    # on first start, in every scope. See app/api_token.py (ensure_takeover_token).
    takeover_token: str | None = Field(None, alias="TAKEOVER_TOKEN", repr=False, exclude=True)
    takeover_token_file: str = Field("/data/takeover-token", alias="TAKEOVER_TOKEN_FILE")
    # The old default: a loopback controller with no token serves every
    # route unauthenticated. "Loopback" is the host publish mapping, not who can
    # reach port 8000, so any container on the compose network can drive the API;
    # hence off by default. Never applies to an exposed or production controller.
    api_allow_tokenless_loopback: bool = Field(False, alias="API_ALLOW_TOKENLESS_LOOPBACK")
    # Whether this API is reachable off-box. Defaults to `exposed` on purpose:
    # an undeclared deployment is assumed reachable and must carry a token, so a
    # hand-rolled compose file that publishes on 0.0.0.0 fails closed. The base
    # compose declares `loopback` to match its 127.0.0.1 publish mapping.
    # See app/auth_policy.py.
    api_bind_scope: Literal["loopback", "exposed"] = Field("exposed", alias="API_BIND_SCOPE")
    log_level: str = Field("INFO", alias="LOG_LEVEL")
    browser_ws_endpoint: str | None = Field(
        None,
        validation_alias=AliasChoices("BROWSER_WS_ENDPOINT", "BROWSER_CDP_ENDPOINT"),
        repr=False,
    )
    browser_ws_endpoint_file: str = Field(
        "/data/browser-profile/browser-ws-endpoint.txt",
        validation_alias=AliasChoices("BROWSER_WS_ENDPOINT_FILE", "BROWSER_CDP_WS_ENDPOINT_FILE"),
    )
    takeover_url: str = Field(
        "http://localhost:6080/vnc.html?autoconnect=true&resize=scale",
        alias="TAKEOVER_URL",
        repr=False,
    )
    remote_access_info_path: str = Field(
        "/data/tunnels/reverse-ssh.json",
        alias="REMOTE_ACCESS_INFO_PATH",
    )
    remote_access_stale_after_seconds: float = Field(
        45.0,
        alias="REMOTE_ACCESS_STALE_AFTER_SECONDS",
    )
    artifact_root: str = Field("/data/artifacts", alias="ARTIFACT_ROOT")
    upload_root: str = Field("/data/uploads", alias="UPLOAD_ROOT")
    auth_root: str = Field("/data/auth", alias="AUTH_ROOT")
    approval_root: str = Field("/data/approvals", alias="APPROVAL_ROOT")
    audit_root: str = Field("/data/audit", alias="AUDIT_ROOT")
    witness_root: str = Field("/data/witness", alias="WITNESS_ROOT")
    state_db_path: str | None = Field(None, alias="STATE_DB_PATH")
    audit_max_events: int = Field(10000, alias="AUDIT_MAX_EVENTS")
    session_store_root: str = Field("/data/sessions", alias="SESSION_STORE_ROOT")
    job_store_root: str = Field("/data/jobs", alias="JOB_STORE_ROOT")
    compliance_template: str | None = Field(None, alias="COMPLIANCE_TEMPLATE")
    compliance_manifest_path: str = Field(
        "/data/compliance-manifest.json",
        alias="COMPLIANCE_MANIFEST_PATH",
    )
    redis_url: str | None = Field(None, alias="REDIS_URL", repr=False)
    session_store_redis_prefix: str = Field(
        "auto_browser:sessions",
        alias="SESSION_STORE_REDIS_PREFIX",
    )
    agent_job_worker_count: int = Field(1, alias="AGENT_JOB_WORKER_COUNT")
    auth_state_encryption_key: str | None = Field(None, alias="AUTH_STATE_ENCRYPTION_KEY", repr=False)
    require_auth_state_encryption: bool = Field(False, alias="REQUIRE_AUTH_STATE_ENCRYPTION")
    auth_state_max_age_hours: float = Field(72.0, alias="AUTH_STATE_MAX_AGE_HOURS")
    harness_root: str = Field("/data/harness", alias="HARNESS_ROOT")
    harness_verifier: str = Field("programmatic", alias="HARNESS_VERIFIER")
    harness_uv_command: str = Field("", alias="HARNESS_UV_COMMAND")
    # Extra environment variable names (comma-separated) the HARNESS_UV_COMMAND child gets on top of the base ones.
    harness_uv_env_passthrough: str = Field("", alias="HARNESS_UV_ENV_PASSTHROUGH")
    harness_explorer_model: str = Field("", alias="HARNESS_EXPLORER_MODEL")
    harness_verifier_model: str = Field("", alias="HARNESS_VERIFIER_MODEL")
    harness_executor_model: str = Field("", alias="HARNESS_EXECUTOR_MODEL")
    # Runs and staged candidates older than this many days are removed (0 or less, the default, keeps them: staging
    # holds a candidate's only copy, and an upgrade must delete nothing); at most this many runs are kept per
    # operator before a new one is refused (0 or less means no cap).
    harness_retention_days: float = Field(0.0, alias="HARNESS_RETENTION_DAYS")
    harness_max_runs_per_operator: int = Field(0, alias="HARNESS_MAX_RUNS_PER_OPERATOR")
    # Mesh: signed delegation between auto-browser nodes (docs/mesh.md). Off by default.
    mesh_enabled: bool = Field(False, alias="MESH_ENABLED")
    mesh_identity_dir: str = Field("/data/mesh/identity", alias="MESH_IDENTITY_DIR")
    mesh_peers_path: str = Field("/data/mesh/peers.json", alias="MESH_PEERS_PATH")
    mesh_timestamp_window: float = Field(30.0, alias="MESH_TIMESTAMP_WINDOW")
    # /mesh/receive skips the bearer token, so its body is capped before anything is parsed.
    mesh_max_body_bytes: int = Field(1024 * 1024, alias="MESH_MAX_BODY_BYTES")
    memory_root: str = Field("/data/memory", alias="MEMORY_ROOT")
    memory_enabled: bool = Field(True, alias="MEMORY_ENABLED")
    ocr_enabled: bool = Field(True, alias="OCR_ENABLED")
    ocr_language: str = Field("eng", alias="OCR_LANGUAGE")
    ocr_max_blocks: int = Field(20, alias="OCR_MAX_BLOCKS")
    ocr_text_limit: int = Field(1200, alias="OCR_TEXT_LIMIT")
    ocr_timeout_seconds: float = Field(OCR_TIMEOUT_SECONDS, alias="OCR_TIMEOUT_SECONDS")
    operator_id_header: str = Field("X-Operator-Id", alias="OPERATOR_ID_HEADER")
    operator_name_header: str = Field("X-Operator-Name", alias="OPERATOR_NAME_HEADER")
    require_operator_id: bool = Field(False, alias="REQUIRE_OPERATOR_ID")
    mcp_allowed_origins: str = Field("", alias="MCP_ALLOWED_ORIGINS")
    controller_allowed_hosts: str = Field("", alias="CONTROLLER_ALLOWED_HOSTS")
    # lean, curated or full; MCP_TOOL_PACKS adds packs (name) or removes them (-name) on top. Both are
    # checked when the tool gateway is built: an unknown pack stops startup, an unknown profile warns.
    mcp_tool_profile: str = Field("curated", alias="MCP_TOOL_PROFILE")
    mcp_tool_packs: str = Field("", alias="MCP_TOOL_PACKS")
    metrics_enabled: bool = Field(True, alias="METRICS_ENABLED")
    session_isolation_mode: Literal["shared_browser_node", "docker_ephemeral"] = Field(
        "shared_browser_node", alias="SESSION_ISOLATION_MODE"
    )
    isolated_browser_image: str = Field(
        "auto-browser-browser-node:latest",
        alias="ISOLATED_BROWSER_IMAGE",
    )
    isolated_browser_container_prefix: str = Field(
        "browser-session",
        alias="ISOLATED_BROWSER_CONTAINER_PREFIX",
    )
    isolated_browser_wait_timeout_seconds: int = Field(
        45,
        alias="ISOLATED_BROWSER_WAIT_TIMEOUT_SECONDS",
    )
    isolated_browser_keep_containers: bool = Field(
        False,
        alias="ISOLATED_BROWSER_KEEP_CONTAINERS",
    )
    isolated_browser_bind_host: str = Field("127.0.0.1", alias="ISOLATED_BROWSER_BIND_HOST")
    # Handed to each isolated browser container, whose noVNC port is published
    # on ISOLATED_BROWSER_BIND_HOST. See browser-node/entrypoint.sh.
    vnc_password: str | None = Field(None, alias="VNC_PASSWORD", repr=False)
    # Chromium's own sandbox in browser-node and every isolated container (browser-node/sandbox.mjs). auto runs
    # it sandboxed and falls back to unsandboxed with a WARNING naming the cause; on refuses to run unsandboxed;
    # off never tries and applies no custom seccomp profile to isolated containers (Docker's default).
    browser_sandbox: Literal["auto", "on", "off"] = Field("auto", alias="BROWSER_SANDBOX")
    # The seccomp profile isolated containers get under auto and on (sent to the daemon as JSON). Under on, a
    # missing file refuses the session; under auto the container starts with Docker's default and falls back.
    isolated_browser_seccomp_profile: str = Field(
        str(SECCOMP_PROFILE_PATH),
        alias="ISOLATED_BROWSER_SECCOMP_PROFILE",
    )
    isolated_browser_mem_limit: str = Field("4g", alias="ISOLATED_BROWSER_MEM_LIMIT")
    isolated_browser_pids_limit: int = Field(2048, alias="ISOLATED_BROWSER_PIDS_LIMIT")
    isolated_browser_cpus: float = Field(0.0, alias="ISOLATED_BROWSER_CPUS")
    isolated_takeover_host: str = Field("127.0.0.1", alias="ISOLATED_TAKEOVER_HOST")
    isolated_takeover_scheme: str = Field("http", alias="ISOLATED_TAKEOVER_SCHEME")
    # May carry {port} (the host port Docker published for the container's noVNC, always, even when the URL itself
    # has no port) and {session_id}. A proxy that maps a path to a container needs one of them: with
    # ISOLATED_TAKEOVER_PORT none or a number and a bare path, every isolated session's link has the same address.
    isolated_takeover_path: str = Field(
        "/vnc.html?autoconnect=true&resize=scale",
        alias="ISOLATED_TAKEOVER_PATH",
    )
    # The port put in an isolated session's takeover URL. auto: the host port Docker published for the
    # container's noVNC (the default). none: no port at all, for a reverse proxy that serves the takeover host
    # on the scheme's own port and forwards to the container itself. A number: that fixed external port instead.
    isolated_takeover_port: str = Field("auto", alias="ISOLATED_TAKEOVER_PORT")
    # per_session gives each docker_ephemeral browser its own bridge network,
    # joined by the controller, so one session's browser cannot reach another's
    # Playwright server (9223), noVNC (6080) or the shared browser-node. shared
    # is the explicit opt-out: every browser on one network, the old behavior.
    isolated_browser_network_mode: Literal["per_session", "shared"] = Field(
        "per_session",
        alias="ISOLATED_BROWSER_NETWORK_MODE",
    )
    # Only read in shared mode; per_session ignores it (with a startup warning).
    isolated_browser_network: str | None = Field(None, alias="ISOLATED_BROWSER_NETWORK")
    isolated_host_data_root: str | None = Field(None, alias="ISOLATED_HOST_DATA_ROOT")
    isolated_docker_host: str | None = Field(None, alias="ISOLATED_DOCKER_HOST")
    isolated_tunnel_enabled: bool = Field(False, alias="ISOLATED_TUNNEL_ENABLED")
    isolated_tunnel_host: str | None = Field(
        None,
        validation_alias=AliasChoices("ISOLATED_TUNNEL_HOST", "REVERSE_SSH_HOST"),
    )
    isolated_tunnel_port: int = Field(
        22,
        validation_alias=AliasChoices("ISOLATED_TUNNEL_PORT", "REVERSE_SSH_PORT"),
    )
    isolated_tunnel_user: str | None = Field(
        None,
        validation_alias=AliasChoices("ISOLATED_TUNNEL_USER", "REVERSE_SSH_USER"),
    )
    isolated_tunnel_key_path: str = Field("/data/ssh/id_ed25519", alias="ISOLATED_TUNNEL_KEY_PATH")
    isolated_tunnel_known_hosts_path: str = Field(
        "/data/ssh/known_hosts",
        alias="ISOLATED_TUNNEL_KNOWN_HOSTS_PATH",
    )
    isolated_tunnel_strict_host_key_checking: str = Field(
        "yes",
        alias="ISOLATED_TUNNEL_STRICT_HOST_KEY_CHECKING",
    )
    isolated_tunnel_remote_bind_address: str = Field(
        "127.0.0.1",
        alias="ISOLATED_TUNNEL_REMOTE_BIND_ADDRESS",
    )
    isolated_tunnel_remote_port_start: int = Field(16181, alias="ISOLATED_TUNNEL_REMOTE_PORT_START")
    isolated_tunnel_remote_port_end: int = Field(16240, alias="ISOLATED_TUNNEL_REMOTE_PORT_END")
    isolated_tunnel_server_alive_interval: int = Field(
        30,
        alias="ISOLATED_TUNNEL_SERVER_ALIVE_INTERVAL",
    )
    isolated_tunnel_server_alive_count_max: int = Field(
        3,
        alias="ISOLATED_TUNNEL_SERVER_ALIVE_COUNT_MAX",
    )
    isolated_tunnel_info_interval_seconds: float = Field(
        10.0,
        alias="ISOLATED_TUNNEL_INFO_INTERVAL_SECONDS",
    )
    isolated_tunnel_startup_grace_seconds: float = Field(
        1.0,
        alias="ISOLATED_TUNNEL_STARTUP_GRACE_SECONDS",
    )
    isolated_tunnel_access_mode: str = Field(
        "private",
        validation_alias=AliasChoices("ISOLATED_TUNNEL_ACCESS_MODE", "REVERSE_SSH_ACCESS_MODE"),
    )
    isolated_tunnel_public_host: str | None = Field(
        None,
        validation_alias=AliasChoices("ISOLATED_TUNNEL_PUBLIC_HOST", "REVERSE_SSH_PUBLIC_HOST"),
    )
    isolated_tunnel_public_scheme: str = Field(
        "http",
        validation_alias=AliasChoices("ISOLATED_TUNNEL_PUBLIC_SCHEME", "REVERSE_SSH_PUBLIC_SCHEME"),
    )
    isolated_tunnel_local_host: str = Field("host.docker.internal", alias="ISOLATED_TUNNEL_LOCAL_HOST")
    isolated_tunnel_info_root: str = Field("/data/tunnels/sessions", alias="ISOLATED_TUNNEL_INFO_ROOT")
    allowed_hosts: str = Field("example.com,localhost,127.0.0.1,::1", alias="ALLOWED_HOSTS")
    # Stop a top-level navigation to a host ALLOWED_HOSTS refuses before the browser sends it
    # (app/browser/request_gate.py). The post-commit guard stays on either way; off, it is the only one.
    pre_request_blocking: bool = Field(True, alias="PRE_REQUEST_BLOCKING")
    default_viewport_width: int = Field(1280, alias="DEFAULT_VIEWPORT_WIDTH")
    default_viewport_height: int = Field(800, alias="DEFAULT_VIEWPORT_HEIGHT")
    # False: the controller starts without connecting to the shared browser-node, and the first call that needs the
    # browser connects (the root image's MCP inspection, which runs no browser-node).
    connect_at_startup: bool = Field(True, alias="CONNECT_AT_STARTUP")
    connect_retries: int = Field(60, alias="CONNECT_RETRIES")
    connect_retry_delay_seconds: float = Field(1.0, alias="CONNECT_RETRY_DELAY_SECONDS")
    max_sessions: int = Field(1, alias="MAX_SESSIONS")
    require_approval_for_uploads: bool = Field(True, alias="REQUIRE_APPROVAL_FOR_UPLOADS")
    approval_ttl_minutes: int = Field(15, alias="APPROVAL_TTL_MINUTES")
    # Days a decided approval (approved, rejected or executed) is kept after its decision; then its record is
    # deleted, at startup and in each maintenance sweep (ApprovalStore.prune_decided). 0 keeps them all.
    approval_retention_days: float = Field(30.0, alias="APPROVAL_RETENTION_DAYS")
    # Operator ids (named credentials) refused an approve of an approval they asked for; comma-separated, empty
    # (the default) refuses nobody. An agent's approval under AUTONOMOUS_APPROVALS is not affected.
    approval_refuse_self_approval_operators: str = Field("", alias="APPROVAL_REFUSE_SELF_APPROVAL_OPERATORS")
    # Lets agents approve their own pending actions: MCP browser.approve_approval
    # and the built-in agent loop. Off, an operator approves every one.
    # An operator's rejection pauses the agent's own approvals until the pause is lifted
    # (ApprovalStore.lift_agent_pause) or an operator approves each rejected approval it holds.
    autonomous_approvals: bool = Field(False, alias="AUTONOMOUS_APPROVALS")
    # Runs every MCP tool that has a governed_kind, and every step of the agent
    # loop, as `governed` whatever workflow_profile the caller passed. Off,
    # governed approvals are the calling agent's choice. See
    # docs/production-hardening.md.
    force_governed_approvals: bool = Field(False, alias="FORCE_GOVERNED_APPROVALS")
    witness_enabled: bool = Field(True, alias="WITNESS_ENABLED")
    witness_protection_mode_default: Literal["normal", "confidential"] = Field(
        "normal",
        alias="WITNESS_PROTECTION_MODE_DEFAULT",
    )
    witness_remote_url: str | None = Field(None, alias="WITNESS_REMOTE_URL", repr=False)
    witness_remote_api_key: str | None = Field(None, alias="WITNESS_REMOTE_API_KEY", repr=False)
    witness_remote_tenant_id: str | None = Field(None, alias="WITNESS_REMOTE_TENANT_ID")
    witness_remote_timeout_seconds: float = Field(0.75, alias="WITNESS_REMOTE_TIMEOUT_SECONDS")
    witness_remote_verify_tls: bool = Field(True, alias="WITNESS_REMOTE_VERIFY_TLS")
    witness_remote_required_for_confidential: bool = Field(
        False,
        alias="WITNESS_REMOTE_REQUIRED_FOR_CONFIDENTIAL",
    )
    enable_tracing: bool = Field(False, alias="ENABLE_TRACING")
    action_timeout_ms: int = Field(15000, alias="ACTION_TIMEOUT_MS")
    request_rate_limit_enabled: bool = Field(True, alias="REQUEST_RATE_LIMIT_ENABLED")
    request_rate_limit_requests: int = Field(120, alias="REQUEST_RATE_LIMIT_REQUESTS")
    request_rate_limit_window_seconds: int = Field(60, alias="REQUEST_RATE_LIMIT_WINDOW_SECONDS")
    request_rate_limit_max_buckets: int = Field(4096, alias="REQUEST_RATE_LIMIT_MAX_BUCKETS")
    request_rate_limit_exempt_paths: str = Field(
        "/healthz,/readyz,/docs,/openapi.json,/redoc,/artifacts,/metrics",
        alias="REQUEST_RATE_LIMIT_EXEMPT_PATHS",
    )
    mcp_session_store_path: str = Field("/data/mcp/sessions.json", alias="MCP_SESSION_STORE_PATH")
    cleanup_on_startup: bool = Field(True, alias="CLEANUP_ON_STARTUP")
    cleanup_interval_seconds: float = Field(3600.0, alias="CLEANUP_INTERVAL_SECONDS")
    artifact_retention_hours: float = Field(168.0, alias="ARTIFACT_RETENTION_HOURS")
    # A page starts these downloads, not the operator: past either cap the file is not kept.
    download_max_bytes: int = Field(268435456, alias="DOWNLOAD_MAX_BYTES")
    downloads_max_per_session: int = Field(100, alias="DOWNLOADS_MAX_PER_SESSION")
    upload_retention_hours: float = Field(168.0, alias="UPLOAD_RETENTION_HOURS")
    auth_retention_hours: float = Field(168.0, alias="AUTH_RETENTION_HOURS")

    openai_api_key: str | None = Field(None, alias="OPENAI_API_KEY", repr=False)
    openai_base_url: str = Field("https://api.openai.com/v1", alias="OPENAI_BASE_URL", repr=False)
    openai_model: str = Field("gpt-6.1-sol", alias="OPENAI_MODEL")
    openai_auth_mode: str = Field("api", alias="OPENAI_AUTH_MODE")
    openai_cli_path: str = Field("codex", alias="OPENAI_CLI_PATH")
    openai_cli_model: str | None = Field(None, alias="OPENAI_CLI_MODEL")
    openai_host_bridge_socket: str = Field(
        "/data/host-bridge/codex.sock",
        alias="OPENAI_HOST_BRIDGE_SOCKET",
    )
    # How the Codex CLI is allowed to execute on the host. Both Codex paths used
    # to pass --dangerously-bypass-approvals-and-sandbox unconditionally; they
    # now run sandboxed unless a deployment opts back in. See app/codex_sandbox.py.
    codex_sandbox_mode: str = Field("read-only", alias="CODEX_SANDBOX_MODE")
    codex_allow_host_exec: bool = Field(False, alias="CODEX_BRIDGE_ALLOW_HOST_EXEC")

    anthropic_api_key: str | None = Field(None, alias="ANTHROPIC_API_KEY", repr=False)
    anthropic_base_url: str = Field(ANTHROPIC_DEFAULT_BASE_URL, alias="ANTHROPIC_BASE_URL", repr=False)
    anthropic_version: str = Field("2023-06-01", alias="ANTHROPIC_VERSION")
    claude_model: str = Field("claude-sonnet-4-6", alias="CLAUDE_MODEL")
    vision_model: str = Field("claude-haiku-4-5-20251001", alias="VISION_MODEL")
    claude_auth_mode: str = Field("api", alias="CLAUDE_AUTH_MODE")
    claude_cli_path: str = Field("claude", alias="CLAUDE_CLI_PATH")
    claude_cli_model: str | None = Field(None, alias="CLAUDE_CLI_MODEL")

    gemini_api_key: str | None = Field(None, alias="GEMINI_API_KEY", repr=False)
    gemini_base_url: str = Field(
        "https://generativelanguage.googleapis.com/v1beta",
        alias="GEMINI_BASE_URL",
        repr=False,
    )
    gemini_model: str = Field("gemini-3.5-flash", alias="GEMINI_MODEL")
    gemini_auth_mode: str = Field("api", alias="GEMINI_AUTH_MODE")
    gemini_cli_path: str = Field("gemini", alias="GEMINI_CLI_PATH")
    gemini_cli_model: str | None = Field(None, alias="GEMINI_CLI_MODEL")
    cli_home: str | None = Field("/data/cli-home", alias="CLI_HOME")
    # Extra environment variable names (comma-separated) handed to provider CLI children as-is.
    cli_provider_env_passthrough: str = Field("", alias="CLI_PROVIDER_ENV_PASSTHROUGH")
    # false: provider CLIs start without their Landlock sandbox (app/cli_sandbox.py), as before 1.18.0, with one
    # warning; with CLI_SANDBOX_REQUIRED=true no provider CLI runs at all.
    cli_sandbox_enabled: bool = Field(True, alias="CLI_SANDBOX_ENABLED")
    # true: no provider CLI is run where app/cli_sandbox.py reports one of the conditions its module text lists.
    # false: one warning, and the CLI runs.
    cli_sandbox_required: bool = Field(False, alias="CLI_SANDBOX_REQUIRED")
    # Directories (comma-separated, absolute, with no '..' part) a sandboxed provider CLI may write besides its home,
    # the temp directories and /dev: a CODEX_HOME or CLAUDE_CONFIG_DIR kept elsewhere, a directory a tool of yours
    # writes.
    cli_sandbox_writable: str = Field("", alias="CLI_SANDBOX_WRITABLE")

    # OpenAI-compatible providers, all served by one generic adapter. Set the API key
    # (and, for openrouter/openai_compatible, a model) to enable each. base_url defaults
    # are stable; model defaults are current-but-overridable.
    openrouter_api_key: str | None = Field(None, alias="OPENROUTER_API_KEY", repr=False)
    openrouter_base_url: str = Field("https://openrouter.ai/api/v1", alias="OPENROUTER_BASE_URL", repr=False)
    openrouter_model: str = Field("", alias="OPENROUTER_MODEL")

    xai_api_key: str | None = Field(None, alias="XAI_API_KEY", repr=False)
    xai_base_url: str = Field("https://api.x.ai/v1", alias="XAI_BASE_URL", repr=False)
    xai_model: str = Field("grok-4", alias="XAI_MODEL")

    deepseek_api_key: str | None = Field(None, alias="DEEPSEEK_API_KEY", repr=False)
    deepseek_base_url: str = Field("https://api.deepseek.com/v1", alias="DEEPSEEK_BASE_URL", repr=False)
    deepseek_model: str = Field("deepseek-chat", alias="DEEPSEEK_MODEL")

    minimax_api_key: str | None = Field(None, alias="MINIMAX_API_KEY", repr=False)
    minimax_base_url: str = Field("https://api.minimax.io/v1", alias="MINIMAX_BASE_URL", repr=False)
    minimax_model: str = Field("MiniMax-M3", alias="MINIMAX_MODEL")

    openai_compatible_api_key: str | None = Field(None, alias="OPENAI_COMPATIBLE_API_KEY", repr=False)
    openai_compatible_base_url: str = Field("", alias="OPENAI_COMPATIBLE_BASE_URL", repr=False)
    openai_compatible_model: str = Field("", alias="OPENAI_COMPATIBLE_MODEL")

    model_request_timeout_seconds: float = Field(60.0, alias="MODEL_REQUEST_TIMEOUT_SECONDS")
    model_max_retries: int = Field(2, alias="MODEL_MAX_RETRIES")
    model_retry_backoff_seconds: float = Field(1.0, alias="MODEL_RETRY_BACKOFF_SECONDS")

    # Interaction pacing
    human_typing_min_delay_ms: int = Field(40, alias="HUMAN_TYPING_MIN_DELAY_MS")
    human_typing_max_delay_ms: int = Field(130, alias="HUMAN_TYPING_MAX_DELAY_MS")
    human_like_input: bool = Field(True, alias="HUMAN_LIKE_INPUT")
    # Optional client identifier appended to the browser User-Agent as Agent/<name>
    # for sites that ask automated clients to identify themselves.
    agent_identity: str | None = Field(None, alias="AGENT_IDENTITY")

    # Retired settings kept as raw unaliased fields only so startup validation can diagnose them.
    stealth_enabled: str | None = Field(
        None,
        validation_alias=AliasChoices("STEALTH_ENABLED", "stealth_enabled"),
    )
    stealth_profile: str | None = Field(
        None,
        validation_alias=AliasChoices("STEALTH_PROFILE", "stealth_profile"),
    )
    user_agent_pool: str | None = Field(
        None,
        validation_alias=AliasChoices("USER_AGENT_POOL", "user_agent_pool"),
    )

    # Approval webhooks — notified each time a call is held for a pending approval, not when one is decided
    approval_webhook_url: str | None = Field(None, alias="APPROVAL_WEBHOOK_URL", repr=False)
    approval_webhook_secret: str | None = Field(None, alias="APPROVAL_WEBHOOK_SECRET", repr=False)
    # Off: a webhook host that is, or resolves to, any address that is not global is refused (app/webhooks.py). On,
    # for a receiver on the compose network, the LAN or a tailnet: loopback and the private ranges are allowed too.
    # Cloud metadata is always refused.
    approval_webhook_allow_private_targets: bool = Field(False, alias="APPROVAL_WEBHOOK_ALLOW_PRIVATE_TARGETS")

    # Perception presets — default mode for /observe
    # text: no screenshot, no OCR — accessibility tree + text extraction only
    # fast: screenshot only (skip OCR and accessibility tree)
    # normal: screenshot + OCR + accessibility tree (current default)
    # rich: normal + extended text + full DOM outline
    perception_preset_default: str = Field("normal", alias="PERCEPTION_PRESET_DEFAULT")

    # Skip OCR on normal/rich observes when text extraction already produced usable
    # content (non-empty text_excerpt + available accessibility tree). Never skipped
    # while screenshot PII scrubbing is active, since scrubbing consumes OCR blocks.
    # Escape hatch: set to false to always run OCR.
    ocr_skip_when_text_available: bool = Field(True, alias="OCR_SKIP_WHEN_TEXT_AVAILABLE")

    # SSE keepalive — how often to send a comment to prevent proxy timeouts
    sse_keepalive_seconds: float = Field(15.0, alias="SSE_KEEPALIVE_SECONDS")

    # Proxy (session-level override supported in POST /sessions only when allowlisted)
    default_proxy_server: str | None = Field(None, alias="DEFAULT_PROXY_SERVER", repr=False)
    default_proxy_username: str | None = Field(None, alias="DEFAULT_PROXY_USERNAME")
    default_proxy_password: str | None = Field(None, alias="DEFAULT_PROXY_PASSWORD", repr=False)
    # Comma-separated explicit proxy_server targets allowed on POST /sessions, and for a persona saved through
    # POST /proxy-personas or browser.create_proxy_persona (empty = refuse all explicit proxy_server overrides and
    # every such persona; operator DEFAULT_PROXY_SERVER and the operator's own PROXY_PERSONA_FILE entries still work).
    # Entries may be exact scheme://host[:port], host:port, or host (no wildcards).
    allowed_proxy_hosts: str = Field("", alias="ALLOWED_PROXY_HOSTS")

    # Proxy personas — path to JSON file mapping name → {server, username, password}
    proxy_persona_file: str | None = Field(None, alias="PROXY_PERSONA_FILE")

    # PII scrubbing
    pii_scrub_enabled: bool = Field(True, alias="PII_SCRUB_ENABLED")
    pii_scrub_screenshot: bool = Field(True, alias="PII_SCRUB_SCREENSHOT")
    # With screenshot scrubbing on but no OCR to drive it, withhold the screenshot (and fail
    # /readiness) instead of returning it unscrubbed with a warning.
    pii_scrub_screenshot_strict: bool = Field(False, alias="PII_SCRUB_SCREENSHOT_STRICT")
    # Also redact the before/after snapshot of every action. It runs OCR twice
    # per action; false makes actions much faster and leaves those images
    # unredacted (observations stay redacted).
    pii_scrub_action_screenshots: bool = Field(True, alias="PII_SCRUB_ACTION_SCREENSHOTS")
    pii_scrub_network: bool = Field(True, alias="PII_SCRUB_NETWORK")
    pii_scrub_console: bool = Field(True, alias="PII_SCRUB_CONSOLE")
    pii_scrub_patterns: str = Field("", alias="PII_SCRUB_PATTERNS")  # "" = all patterns
    pii_scrub_replacement: str = Field("[REDACTED]", alias="PII_SCRUB_REPLACEMENT")
    pii_scrub_audit_report: bool = Field(True, alias="PII_SCRUB_AUDIT_REPORT")

    # Network inspector
    network_inspector_enabled: bool = Field(True, alias="NETWORK_INSPECTOR_ENABLED")
    network_inspector_max_entries: int = Field(500, alias="NETWORK_INSPECTOR_MAX_ENTRIES")
    network_inspector_capture_bodies: bool = Field(True, alias="NETWORK_INSPECTOR_CAPTURE_BODIES")
    network_inspector_body_max_bytes: int = Field(16384, alias="NETWORK_INSPECTOR_BODY_MAX_BYTES")

    # CDP attach mode — connect to an already-running Chrome instance
    cdp_connect_url: str | None = Field(None, alias="CDP_CONNECT_URL", repr=False)
    # The operator's declaration that the Chrome reached over CDP (CDP_CONNECT_URL, browser.cdp_attach) was
    # started with --disable-features=BlockOriginHeaderModificationOnRedirect,AvoidCorsURLLoaderRestartOnRedirect
    # (request_gate.REDIRECT_ORIGIN_SWITCH). Without the first, older Chrome fails a cross-origin POST redirect the
    # pre-request gate let through, so the gate stops it itself and says why; without the second, some Chrome builds
    # abort credentialed, preflighted cross-origin redirects in every tab while the gate is attached
    # (docs/deployment.md lists the builds measured).
    cdp_block_origin_on_redirect_disabled: bool = Field(False, alias="CDP_BLOCK_ORIGIN_ON_REDIRECT_DISABLED")

    # Shadow browsing — enable headed mode for debugging
    # Off by default: it launches a headed Chromium inside the controller (its
    # sandbox required, so it does not start without one, but not verified),
    # next to every secret the controller holds, and the shipped image has
    # neither a browser nor a display for it anyway.
    shadow_browse_enabled: bool = Field(False, alias="SHADOW_BROWSE_ENABLED")
    # Post-session skill review by an LLM. Off unless asked for; nothing calls
    # the model yet.
    curator_enabled: bool = Field(False, alias="CURATOR_ENABLED")
    curator_provider: str = Field("claude", alias="CURATOR_PROVIDER")
    curator_model: str | None = Field(None, alias="CURATOR_MODEL")

    # Cron / webhook triggers
    cron_store_path: str = Field("/data/crons/crons.json", alias="CRON_STORE_PATH")
    cron_max_jobs: int = Field(50, alias="CRON_MAX_JOBS")
    # The zone cron schedules are read in, the same for the scheduler and every job: UTC unless set, not the host's.
    cron_timezone: str = Field("UTC", alias="CRON_TIMEZONE")

    # Shared session links
    share_token_secret: str | None = Field(None, alias="SHARE_TOKEN_SECRET", repr=False)
    # The life of a link whose mint names none. One longer than a link may live is read as that, with a warning.
    share_token_ttl_minutes: int = Field(60, alias="SHARE_TOKEN_TTL_MINUTES")
    # Which sessions' links were revoked, and up to which stamp (DELETE /sessions/{id}/share): kept so a restart does
    # not bring a revoked link back.
    share_revocation_store_path: str = Field("/data/share/revocations.json", alias="SHARE_REVOCATION_STORE_PATH")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @field_validator(
        "api_bearer_token",
        "takeover_token",
        "witness_remote_api_key",
        "openai_api_key",
        "anthropic_api_key",
        "gemini_api_key",
        "openrouter_api_key",
        "xai_api_key",
        "deepseek_api_key",
        "minimax_api_key",
        "openai_compatible_api_key",
        mode="before",
    )
    @classmethod
    def _strip_secret(cls, value: object) -> object:
        # A key pasted with a space or newline around it went out as-is, and the provider
        # answered 401 (OpenRouter: "Missing Authentication header").
        # A whitespace-only API_BEARER_TOKEN was a credential that "Bearer" plus the same
        # whitespace satisfied (40 spaces even cleared the 32-character floor); it is unset now.
        if isinstance(value, str):
            return value.strip() or None
        return value

    @field_validator("agent_identity", mode="before")
    @classmethod
    def _validate_agent_identity(cls, value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("AGENT_IDENTITY must match [A-Za-z0-9._-]{1,64}")
        text = value.strip()
        if not text:
            return None
        if not AGENT_IDENTITY_PATTERN.fullmatch(text):
            raise ValueError("AGENT_IDENTITY must match [A-Za-z0-9._-]{1,64}")
        return text

    @model_validator(mode="after")
    def _enforce_agent_identity_pacing(self) -> "Settings":
        if self.agent_identity:
            if "human_like_input" in self.model_fields_set and self.human_like_input:
                raise ValueError(
                    "HUMAN_LIKE_INPUT=true cannot be combined with AGENT_IDENTITY; "
                    "unset HUMAN_LIKE_INPUT or set it to false."
                )
            self.human_like_input = False
        return self

    @field_validator("stealth_enabled", "stealth_profile", "user_agent_pool", mode="before")
    @classmethod
    def _validate_retired_settings(cls, value: object, info: ValidationInfo) -> None:
        if value is None:
            return None
        field_name = info.field_name or ""
        env_name = field_name.upper()
        if isinstance(value, bool):
            if field_name == "stealth_enabled" and value:
                raise ValueError(
                    "STEALTH_ENABLED has been removed and can no longer be enabled; "
                    "remove STEALTH_ENABLED from your environment or .env file."
                )
            logger.warning(
                "%s=%s is ignored because this setting has been removed; remove it from your environment or .env file",
                env_name,
                quoted_for_log(value),
            )
            return None
        text = str(value).strip()
        if not text:
            return None
        if field_name == "stealth_enabled" and text.lower() in _RETIRED_TRUE_VALUES:
            raise ValueError(
                "STEALTH_ENABLED has been removed and can no longer be enabled; "
                "remove STEALTH_ENABLED from your environment or .env file."
            )
        logger.warning(
            "%s=%s is ignored because this setting has been removed; remove it from your environment or .env file",
            env_name,
            quoted_for_log(value),
        )
        return None

    @field_validator("*")
    @classmethod
    def _floats_are_finite(cls, value: object, info: ValidationInfo) -> object:
        # nan compares false with everything, so a nan retention swept every artifact and a nan timeout never fired.
        # Zero and negative stay valid: ARTIFACT_RETENTION_HOURS <= 0 means "keep forever".
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"{info.field_name} must be a finite number, got {value!r}")
        return value

    @field_validator("isolated_takeover_path")
    @classmethod
    def _validate_takeover_path(cls, value: str) -> str:
        # A typo here stops startup, as a bad ISOLATED_TAKEOVER_PORT does, and not the first session.
        try:
            fields = [field for field in string.Formatter().parse(value) if field[1] is not None]
        except ValueError as exc:
            raise ValueError(f"ISOLATED_TAKEOVER_PATH is not a valid template: {error_text(exc)}") from exc
        unknown = {name for _, name, _, _ in fields} - {"port", "session_id"}
        if unknown:
            raise ValueError(
                "ISOLATED_TAKEOVER_PATH may only use {port} and {session_id}, not "
                + ", ".join("{" + name + "}" for name in sorted(unknown))
            )
        # A format spec can hold a placeholder of its own, which the name check above does not see, and any other
        # spec or conversion could change the port or the id in the link.
        if any(spec or conversion for _, _, spec, conversion in fields):
            raise ValueError("ISOLATED_TAKEOVER_PATH takes {port} and {session_id} with no format spec or conversion")
        # Without its slash the path would run into the host's name, or into the port, in the URL.
        return value if value.startswith("/") else f"/{value}"

    @field_validator("isolated_takeover_port")
    @classmethod
    def _validate_takeover_port(cls, value: str) -> str:
        text = value.strip().lower()
        if text in {"", "auto"}:
            return "auto"
        if text == "none":
            return "none"
        if text.isdecimal() and 1 <= int(text) <= 65535:
            return str(int(text))
        raise ValueError("ISOLATED_TAKEOVER_PORT must be 'auto', 'none', or a port number between 1 and 65535")

    @field_validator("cron_timezone", mode="before")
    @classmethod
    def _cron_timezone_is_known(cls, value: object) -> object:
        # A misspelt zone stops startup here, with its name in the message, not at the first schedule read in it.
        # "UTC" needs no lookup (APScheduler has it without the zone database); empty is the default, as unset is.
        if not isinstance(value, str):
            return value
        name = value.strip() or "UTC"
        if name != "UTC":
            try:
                ZoneInfo(name)
            except (KeyError, OSError, ValueError):  # not found is a KeyError; a directory name is an OSError
                raise ValueError(
                    f"CRON_TIMEZONE must be an IANA time zone name such as UTC or America/Chicago, got {value!r}"
                ) from None
        return name

    @field_validator("approval_retention_days")
    @classmethod
    def _approval_retention_not_negative(cls, value: float) -> float:
        # Refused, not read as "off" the way the sweep's hours are: this one deletes records, and 0 is how to say keep.
        if value < 0:
            raise ValueError(
                f"APPROVAL_RETENTION_DAYS must be 0 (keep every decided approval) or a number of days, got {value!r}"
            )
        return value

    @field_validator("mesh_timestamp_window")
    @classmethod
    def _mesh_timestamp_window_bounded(cls, value: float) -> float:
        # At 0 or below no envelope fits the window; above the ceiling, see MESH_TIMESTAMP_WINDOW_MAX_SECONDS. Checked
        # with the mesh off too, as an unparseable value is.
        if not 0 < value <= MESH_TIMESTAMP_WINDOW_MAX_SECONDS:
            raise ValueError(
                f"MESH_TIMESTAMP_WINDOW must be more than 0 and at most {MESH_TIMESTAMP_WINDOW_MAX_SECONDS:g} seconds, "
                f"got {value!r}"
            )
        return value

    @field_validator("share_token_ttl_minutes")
    @classmethod
    def _share_link_default_at_most_a_links_life(cls, value: int) -> int:
        # A link minted without a lifetime lives no longer than a caller may ask for (SHARE_TOKEN_MAX_TTL_SECONDS). Read
        # as the longest, not refused: a start with a longer value worked before 1.18.1, when the setting was never
        # applied.
        longest = SHARE_TOKEN_MAX_TTL_SECONDS // 60
        if value > longest:
            logger.warning(
                "SHARE_TOKEN_TTL_MINUTES=%d is longer than a share link may live: a link minted without a lifetime "
                "lives %d minutes",
                value,
                longest,
            )
            return longest
        return value

    @field_validator("ocr_timeout_seconds")
    @classmethod
    def _ocr_timeout_above_zero(cls, value: float) -> float:
        # pytesseract reads 0 as no timeout at all, and a negative one fails every run.
        if value <= 0:
            raise ValueError(f"OCR_TIMEOUT_SECONDS must be more than 0 seconds, got {value!r}")
        return value

    @field_validator("cli_sandbox_writable")
    @classmethod
    def _cli_sandbox_writable_entries(cls, value: str) -> str:
        # A rule on the data directory, or on one that holds it, would open the controller's files to every CLI.
        for entry in (item.strip() for item in value.split(",") if item.strip()):
            written = PurePosixPath(posixpath.normpath("/" + entry.lstrip("/")))
            if entry.startswith("/") and PurePosixPath(CLI_SANDBOX_PROTECTED_ROOT).is_relative_to(written):
                raise ValueError(
                    f"CLI_SANDBOX_WRITABLE must not name {CLI_SANDBOX_PROTECTED_ROOT} or a directory that holds it, "
                    f"got {entry!r}"
                )
            # Linux reads a '..' after the link before it, which a CLI may have made: where it leads is not the text's.
            if ".." in PurePosixPath(entry).parts:
                raise ValueError(f"CLI_SANDBOX_WRITABLE takes no path with a '..' part, got {entry!r}")
            if not os.path.isabs(entry):
                raise ValueError(f"CLI_SANDBOX_WRITABLE takes absolute paths, got {entry!r}")
        return value

    @field_validator("cdp_connect_url", mode="before")
    @classmethod
    def _cdp_connect_url_stripped(cls, value: object) -> object:
        # A quoted .env value or a process variable can carry a trailing CR or LF, which the control-character
        # refusal (runtime_policy) turned into a startup failure. Only the ends are trimmed: one inside is refused.
        if isinstance(value, str):
            return value.strip() or None
        return value

    @field_validator("session_isolation_mode", mode="before")
    @classmethod
    def _isolation_mode_trimmed_and_lowercased(cls, value: object) -> object:
        # An unknown value used to mean the shared browser, silently: it is now refused at startup.
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("browser_sandbox", mode="before")
    @classmethod
    def _browser_sandbox_like_browser_node(cls, value: object) -> object:
        # browser-node/sandbox.mjs parseSetting trims and lowercases, and treats empty as auto: so does this, or
        # " On " would start the browsers and stop the controller.
        if isinstance(value, str):
            return value.strip().lower() or "auto"
        return value

    @field_validator("isolated_browser_seccomp_profile", mode="before")
    @classmethod
    def _empty_profile_is_the_shipped_one(cls, value: object) -> object:
        # Uncommenting `ISOLATED_BROWSER_SECCOMP_PROFILE=` in .env must not mean "no profile".
        if value is None or (isinstance(value, str) and not value.strip()):
            return str(SECCOMP_PROFILE_PATH)
        return value

    @property
    def harness_uv_env_passthrough_names(self) -> list[str]:
        return [item.strip() for item in self.harness_uv_env_passthrough.split(",") if item.strip()]

    @property
    def cli_provider_env_passthrough_names(self) -> list[str]:
        return [item.strip() for item in self.cli_provider_env_passthrough.split(",") if item.strip()]

    @property
    def cli_sandbox_writable_paths(self) -> list[str]:
        return [item.strip() for item in self.cli_sandbox_writable.split(",") if item.strip()]

    @property
    def allowed_host_patterns(self) -> list[str]:
        return [item.strip() for item in self.allowed_hosts.split(",") if item.strip()]

    @property
    def api_admin_operator_ids(self) -> frozenset[str]:
        return frozenset(item.strip() for item in self.api_admin_operators.split(",") if item.strip())

    @property
    def approval_refuse_self_approval_operator_ids(self) -> frozenset[str]:
        return frozenset(
            item.strip() for item in self.approval_refuse_self_approval_operators.split(",") if item.strip()
        )

    @property
    def mcp_allowed_origin_list(self) -> list[str]:
        return [item.strip() for item in self.mcp_allowed_origins.split(",") if item.strip()]

    @property
    def controller_allowed_host_patterns(self) -> list[str]:
        return [item.strip() for item in self.controller_allowed_hosts.split(",") if item.strip()]

    @property
    def request_rate_limit_exempt_path_list(self) -> list[str]:
        return [item.strip() for item in self.request_rate_limit_exempt_paths.split(",") if item.strip()]

    @property
    def environment_name(self) -> str:
        return self.app_env.strip().lower()

    @property
    def is_production(self) -> bool:
        return self.environment_name == "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
