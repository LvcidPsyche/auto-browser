from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import re
import secrets
import shutil
import stat
import string
import threading
from dataclasses import dataclass, field
from pathlib import Path, PurePath, PureWindowsPath
from typing import Any

try:  # pragma: no cover - optional dependency for local host-only unit runs
    import docker
except Exception:  # pragma: no cover - optional dependency for local host-only unit runs
    docker = None

from .browser_sandbox import (
    BROWSER_SANDBOX_STATE_FILENAME,
    SECCOMP_PROFILE_PATH,
    EndpointFileError,
    _printable,
    describe_state,
    load_seccomp_profile,
    read_endpoint_file,
    read_sandbox_state,
    refusal,
    verified_on,
)
from .utils import error_text, error_text_for_log, quoted_for_log, spawn_background_task

logger = logging.getLogger(__name__)

_MANAGED_LABEL = "auto-browser.managed"
_SESSION_ID_LABEL = "auto-browser.session_id"
_MODE_LABEL = "auto-browser.mode"
_ROLE_LABEL = "auto-browser.role"
# browser-node's `browser` user: its entrypoint hands an isolated container's profile/ and downloads/ to it.
_BROWSER_USER = "10001:10001"

# The capabilities browser-node's entrypoint needs as root before setpriv
# drops to the browser user (whose processes then hold none): CHOWN for the
# profile and runtime dirs, DAC_OVERRIDE to remove the endpoint file and write
# the VNC password in browser-owned dirs, KILL to stop node gracefully,
# SETGID/SETUID for setpriv. Everything else is dropped. docker-compose.yml's
# browser-node service lists the same set (test_container_hardening checks).
_BROWSER_NODE_CAP_ADD = ("CHOWN", "DAC_OVERRIDE", "KILL", "SETGID", "SETUID")
_NO_NEW_PRIVILEGES = "no-new-privileges:true"
# A session's runtime dir name: one plain path component (session ids are uuid4 hex; orphans come from iterdir).
_SESSION_DIR_NAME = re.compile(r"[A-Za-z0-9._-]+")

# The controller joins a session network at gateway priority -1, below its own networks' default 0 (see
# _join_session_network). The field exists from Docker Engine 28, API 1.48; older daemons ignore it.
GATEWAY_PRIORITY_OF_SESSION_NETWORKS = -1
GW_PRIORITY_MIN_API_VERSION = (1, 48)

# How long a provision cancelled while its worker thread creates the container and network waits for the thread, so
# what it made is released before the cancellation goes on; a thread that takes longer releases it itself when it ends.
CANCELLED_PROVISION_WAIT_SECONDS = 10.0


def _api_version(text: str) -> tuple[int, int]:
    major, _, minor = text.strip().lstrip("v").partition(".")
    return int(major), int(re.match(r"\d+", minor or "0").group())


# Each isolated session's noVNC gets its own random VNC password. Its 6080 is
# reachable from other sessions' containers (Docker routes to published ports
# across bridges), so one password shared by every container would let code in
# one session, which can read its own copy, open any other's desktop. VNC
# authentication uses only the first 8 characters: 62**8, about 47 bits.
_VNC_PASSWORD_ALPHABET = string.ascii_letters + string.digits
_VNC_PASSWORD_LENGTH = 8


# A drive-letter (C:\ or C:/) or UNC (\\server\share) path: what Docker Desktop on
# Windows reports as a bind mount's Source.
_WINDOWS_PATH = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\)")


def _host_path(value: str) -> PurePath:
    r"""A host path as the daemon will read it.

    Docker Desktop on Windows reports the controller's /data source as
    C:\...\data. Resolved inside the Linux controller it became
    /app/C:\...\data, which the daemon refuses ("too many colons"). Such a
    path is kept verbatim and joined with Windows separators; a POSIX path is
    resolved as before.
    """
    if _WINDOWS_PATH.match(value):
        return PureWindowsPath(value)
    return Path(value).resolve()


def _new_vnc_password() -> str:
    return "".join(secrets.choice(_VNC_PASSWORD_ALPHABET) for _ in range(_VNC_PASSWORD_LENGTH))


def takeover_url_with_password(url: str, password: str) -> str:
    """The takeover URL a human opens, with the noVNC password in the fragment.

    noVNC reads `password` from the fragment first (webutil.js getConfigVar),
    and a browser never sends the fragment to a server, so it stays out of
    access logs. The result is a secret: hand it only to the person taking over.
    """
    if not url or not password:
        return url
    separator = "&" if "#" in url else "#"
    return f"{url}{separator}password={password}"


# The daemon's error when its default address pools are used up. Docker's
# defaults give about 31 bridge networks, two of them already taken by the
# default bridge and the compose network.
_ADDRESS_POOL_EXHAUSTED = "could not find an available, non-overlapping ipv4 address pool"


def _session_labels(session_id: str) -> dict[str, str]:
    return {
        _MANAGED_LABEL: "true",
        _SESSION_ID_LABEL: session_id,
        _MODE_LABEL: "docker_ephemeral",
    }


@dataclass
class IsolatedBrowserRuntime:
    session_id: str
    container_id: str
    container_name: str
    network_name: str
    browser_node_name: str
    profile_dir: Path
    downloads_dir: Path
    ws_endpoint_file: Path
    ws_endpoint: str
    takeover_url: str
    novnc_port: int | None
    tunnel_local_host: str = "host.docker.internal"
    tunnel_local_port: int = 6080
    # True when network_name is this session's own network (per_session mode),
    # which release removes. A shared network is never removed.
    network_owned: bool = False
    # This session's noVNC password. Never logged, stored or put in takeover_url
    # itself: only the human-only takeover link carries it (takeover_url_with_password, for
    # GET /sessions/{id}/takeover-link), never a result the model gets.
    vnc_password: str = field(default="", repr=False)
    # What the container's server.mjs wrote to browser-sandbox.json: Chromium sandboxed or not, and why.
    sandbox: dict[str, Any] | None = None


@dataclass
class PendingBrowserProvision:
    session_id: str
    container: Any
    container_name: str
    network_name: str
    browser_node_name: str
    local_profile_dir: Path
    local_downloads_dir: Path
    ws_endpoint_file: Path
    network_owned: bool = False
    vnc_password: str = field(default="", repr=False)


@dataclass
class _ProvisionHandoff:
    """How a provision's worker thread hands what it made to the provision awaiting it, or releases it itself.

    One lock decides which side releases it: the thread keeps its result here unless the provision was abandoned
    (cancelled) first, and a cancelled provision takes the result kept here. Kept here, not only returned: a shutdown
    cancels the task awaiting the thread too, and a result that had not reached that task was dropped with it."""

    lock: threading.Lock = field(default_factory=threading.Lock)
    abandoned: bool = False
    pending: PendingBrowserProvision | None = None

    def keep(self, pending: PendingBrowserProvision) -> bool:
        """In the thread: keep the result for the provision; False when it was abandoned first."""
        with self.lock:
            if self.abandoned:
                return False
            self.pending = pending
            return True

    def abandon(self) -> PendingBrowserProvision | None:
        """In the cancelled provision: keep nothing from now on, and take what was kept already."""
        with self.lock:
            self.abandoned = True
            pending, self.pending = self.pending, None
            return pending


class DockerBrowserNodeProvisioner:
    def __init__(self, settings, *, client: Any | None = None):
        self.settings = settings
        self._client = client
        self._host_data_root: PurePath | None = None
        # Shared mode only: the one network every browser container joins.
        self._network_name: str | None = None
        # Each live isolated container's browser-sandbox.json, by session id (readiness reports them).
        self._sandbox_states: dict[str, dict[str, Any] | None] = {}
        self._sandbox_lock = threading.Lock()
        self._seccomp_supported: bool | None = None
        self._controller_container_id = os.environ.get("HOSTNAME")
        # The controller's own container, looked up once. per_session joins it
        # to each session network, and _discover_host_data_root reads its mounts.
        self._controller_container: Any | None = None
        # Whether the daemon honours GwPriority (read once), and whether the sort-order hazard was already warned about.
        # Provisions run on worker threads, so both are read and set under one lock.
        self._gw_priority_ok: bool | None = None
        self._gw_hazard_warned = False
        self._gw_lock = threading.Lock()
        # Subnets of the session networks the controller is (or may still be)
        # attached to, by network name. Browser containers never call the
        # controller, so the HTTP layer refuses any peer inside one
        # (peer_is_in_session_network). Written from provision/release threads,
        # read on the event loop.
        self._session_subnets: dict[str, list[ipaddress.IPv4Network | ipaddress.IPv6Network]] = {}
        self._session_subnets_lock = threading.Lock()

    def peer_is_in_session_network(self, host: str) -> bool:
        """Whether a request's direct peer address is inside a live session network.

        Only the direct peer (the ASGI client address), never a forwarded-for
        header. A host that is not an IP address (a test client, a unix socket)
        is never inside one.
        """
        try:
            address = ipaddress.ip_address((host or "").strip())
        except ValueError:
            return False
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        with self._session_subnets_lock:
            subnets = [subnet for tracked in self._session_subnets.values() for subnet in tracked]
        return any(address.version == subnet.version and address in subnet for subnet in subnets)

    def _track_session_subnets(self, network) -> bool:
        """Track a session network's subnets; False when it reports none (provision then fails closed).

        Docker hands a subnet out again only once its old network is gone, so an
        entry for another network overlapping this one is stale (a release that
        could neither leave nor remove its network) and is dropped.
        """
        name = getattr(network, "name", "<unknown>")
        subnets = []
        ipam = (getattr(network, "attrs", None) or {}).get("IPAM") or {}
        for config in ipam.get("Config") or []:
            try:
                subnets.append(ipaddress.ip_network(str((config or {}).get("Subnet") or ""), strict=False))
            except ValueError:
                continue
        if not subnets:
            logger.warning(
                "Session network %s reports no IPAM subnet; requests from it cannot be refused by address", name
            )
            return False
        with self._session_subnets_lock:
            for other, tracked in list(self._session_subnets.items()):
                if other != name and any(
                    old.overlaps(new) for old in tracked for new in subnets if old.version == new.version
                ):
                    logger.info("Dropping stale subnet tracking for %s: %s now holds its range", other, name)
                    del self._session_subnets[other]
            self._session_subnets[name] = subnets
        return True

    def _forget_session_subnets(self, network) -> None:
        with self._session_subnets_lock:
            self._session_subnets.pop(getattr(network, "name", None), None)

    @property
    def _per_session_networks(self) -> bool:
        return self.settings.isolated_browser_network_mode == "per_session"

    async def startup(self) -> None:
        if self.settings.session_isolation_mode != "docker_ephemeral":
            return
        if self._per_session_networks and self.settings.isolated_browser_network:
            logger.warning(
                "ISOLATED_BROWSER_NETWORK=%s is ignored: ISOLATED_BROWSER_NETWORK_MODE=per_session gives each "
                "session its own network. Set ISOLATED_BROWSER_NETWORK_MODE=shared to keep one shared network.",
                self.settings.isolated_browser_network,
            )
        await asyncio.to_thread(self._ensure_context)
        # Ask docker info now, so readiness knows whether the daemon applies seccomp before the first session.
        await asyncio.to_thread(self._daemon_supports_seccomp)
        if self._seccomp_supported is None:
            logger.warning(
                "docker info failed at startup (%s), so whether the daemon applies seccomp is unknown until a session "
                "asks again; under BROWSER_SANDBOX=on readiness warns meanwhile.",
                getattr(self, "_seccomp_error", "unknown error"),
            )
        await asyncio.to_thread(self._reap_orphaned_containers)
        # After the container reap, so the orphans' endpoints are already gone.
        await asyncio.to_thread(self._reap_orphaned_networks)

    def _reap_orphaned_containers(self) -> None:
        """Remove session containers left behind by a previous controller run.

        Runs at startup before any session exists, so every container carrying
        the managed label is an orphan (a crashed or killed controller never got
        to release it). Assumes one controller per Docker host, matching the
        supported single-controller deployment.
        """
        if self.settings.isolated_browser_keep_containers:
            logger.debug("Skipping orphan container sweep: ISOLATED_BROWSER_KEEP_CONTAINERS is enabled")
            return
        client = self._ensure_context()
        try:
            orphans = client.containers.list(all=True, filters={"label": f"{_MANAGED_LABEL}=true"})
        except Exception as exc:
            logger.warning("Could not list orphaned browser containers: %s", error_text_for_log(exc))
            return
        still_running: set[str] = set()
        for container in orphans:
            name = getattr(container, "name", "<unknown>")
            try:
                container.remove(force=True)
            except Exception as exc:
                logger.warning("Failed to remove orphaned browser container %s: %s", name, error_text_for_log(exc))
                # It may still have its profile mounted: leave that directory.
                still_running.add((getattr(container, "labels", None) or {}).get(_SESSION_ID_LABEL, ""))
                continue
            logger.info("Reaped orphaned browser container %s", name)
        self._remove_orphaned_runtime_dirs(keep=still_running)

    def _remove_orphaned_runtime_dirs(self, *, keep: set[str]) -> None:
        """Delete every per-session profile left from a previous run.

        No session survives a controller restart, so each directory under the
        runtime root is an orphan, including the ones whose container was
        already removed by hand before the crash (nothing to reap, profile and
        cookies still on disk).
        """
        root = self._local_runtime_root("")
        try:
            leftovers = [entry.name for entry in root.iterdir() if entry.is_dir()]
        except FileNotFoundError:
            return
        except OSError as exc:
            logger.warning("Could not list leftover session runtime dirs in %s: %s", root, error_text_for_log(exc))
            return
        client = self._ensure_context()
        for session_id in leftovers:
            if session_id not in keep:
                self._remove_runtime_dirs(session_id, client=client)

    def _reap_orphaned_networks(self) -> None:
        """Remove per-session networks left behind by a previous controller run.

        A controller restarted by its restart policy is the same container and
        is still attached to every session network it had joined (attachments
        survive a restart), so each network refuses removal until the controller
        disconnects itself. Runs after the container reap, so the orphaned
        browsers' endpoints are already gone. Inherits the one-controller-per-
        Docker-host assumption of _reap_orphaned_containers.
        """
        client = self._ensure_context()
        try:
            listed = client.networks.list(filters={"label": f"{_MANAGED_LABEL}=true"})
        except Exception as exc:
            logger.warning("Could not list orphaned browser session networks: %s", error_text_for_log(exc))
            return
        orphans = []
        for network in listed:
            # Every label a session network carries, as release checks: a network with the
            # managed label alone is not one of ours to remove.
            labels = (getattr(network, "attrs", None) or {}).get("Labels") or {}
            if labels.get(_MODE_LABEL) == "docker_ephemeral" and labels.get(_SESSION_ID_LABEL):
                orphans.append(network)
        # Until it is left, the restarted controller may still be attached to each one
        # (kept browsers included), so their peers are refused like a live session's.
        for network in orphans:
            self._track_session_subnets(network)
        if self.settings.isolated_browser_keep_containers:
            logger.debug("Skipping orphan network sweep: ISOLATED_BROWSER_KEEP_CONTAINERS is enabled")
            return
        controller_id = self._controller_id_or_none(client)
        for network in orphans:
            name = getattr(network, "name", "<unknown>")
            if controller_id:
                try:
                    network.disconnect(controller_id, force=True)
                except Exception as exc:
                    # Usually "is not connected": nothing to undo.
                    logger.debug(
                        "Controller was not attached to orphaned network %s: %s", name, error_text_for_log(exc)
                    )
                else:
                    self._forget_session_subnets(network)
            try:
                network.remove()
            except Exception as exc:
                logger.warning(
                    "Failed to remove orphaned browser session network %s: %s", name, error_text_for_log(exc)
                )
                continue
            self._forget_session_subnets(network)
            logger.info("Reaped orphaned browser session network %s", name)

    async def provision(self, session_id: str) -> IsolatedBrowserRuntime:
        # A task the caller's cancellation does not reach: cancelling the await itself let the thread go on to create
        # the container and network and dropped what it returned, so nothing released them until the startup sweep.
        handoff = _ProvisionHandoff()
        provisioning = asyncio.ensure_future(asyncio.to_thread(self._provision_unless_abandoned, session_id, handoff))
        try:
            pending = await asyncio.shield(provisioning)
        except asyncio.CancelledError:
            kept = handoff.abandon()
            if kept is None:  # the thread is still at work, and now releases what it makes itself
                releasing = spawn_background_task(self._report_abandoned_provision(provisioning, session_id))
            else:
                # Handed back before the cancel, whether or not it reached `provisioning`: released in a thread
                # started here and now, which the end of a shutting-down event loop waits for.
                releasing = asyncio.get_running_loop().run_in_executor(None, self._release_cancelled_provision, kept)
            await asyncio.wait({releasing}, timeout=CANCELLED_PROVISION_WAIT_SECONDS)
            raise
        if pending is None:  # only a provision whose caller was cancelled returns none, and that raised above
            raise RuntimeError(f"isolated session {session_id}: provisioning was abandoned")
        try:
            ws_endpoint = await self._wait_for_ws_endpoint(pending.container, pending.ws_endpoint_file)
            # Written before the endpoint file, so it is there now (absent only from an image older than 1.14.0).
            # Read once, here: a browser compromised later cannot rewrite what readiness reports for this run.
            sandbox = read_sandbox_state(pending.local_profile_dir / BROWSER_SANDBOX_STATE_FILENAME)
            # Every 1.14 image names the endpoint of the run its state describes: anything else is another run's.
            if sandbox is not None and sandbox.get("endpoint") != ws_endpoint:
                sandbox = {"sandbox": "unknown", "detail": "browser-sandbox.json describes another run"}
            if self.settings.browser_sandbox == "on" and not verified_on(sandbox):
                # Enforced here, not left to the image: an image older than 1.14.0 ignores BROWSER_SANDBOX. The text
                # claims nothing about the container: the rollback below runs after it is written, may fail to
                # remove it, and only stops it under ISOLATED_BROWSER_KEEP_CONTAINERS (CB1-7).
                raise RuntimeError(refusal(f"isolated browser container {pending.container_name}", sandbox))
            await asyncio.to_thread(pending.container.reload)
            ports = pending.container.attrs.get("NetworkSettings", {}).get("Ports", {})
            novnc_port = self._extract_host_port(ports, "6080/tcp")
            takeover_url = self._build_takeover_url(novnc_port, pending.session_id)
            runtime = IsolatedBrowserRuntime(
                session_id=pending.session_id,
                container_id=str(pending.container.id),
                container_name=pending.container_name,
                network_name=pending.network_name,
                browser_node_name=pending.browser_node_name,
                profile_dir=pending.local_profile_dir,
                downloads_dir=pending.local_downloads_dir,
                ws_endpoint_file=pending.ws_endpoint_file,
                ws_endpoint=ws_endpoint,
                takeover_url=takeover_url,
                novnc_port=novnc_port,
                tunnel_local_host=pending.container_name,
                tunnel_local_port=6080,
                network_owned=pending.network_owned,
                vnc_password=pending.vnc_password,
                sandbox=sandbox,
            )
            with self._sandbox_lock:
                self._sandbox_states[runtime.session_id] = sandbox
            return runtime
        except BaseException:
            # BaseException: a cancelled create (client gone, shutdown) left the
            # container running with nothing tracking it until the next restart.
            try:
                await asyncio.to_thread(self._cleanup_pending_container, pending)
            except Exception as exc:  # the original error is the one to raise; this one is logged
                logger.warning(
                    "Could not release browser container %s after a failed provision: %s",
                    pending.container_name,
                    error_text_for_log(exc),
                )
            raise

    def _provision_unless_abandoned(
        self, session_id: str, handoff: _ProvisionHandoff
    ) -> PendingBrowserProvision | None:
        """_provision_container_sync, releasing what it made itself when its caller was cancelled meanwhile.

        In the thread, not on the event loop: a loop that ends first (a shutdown cancels the tasks left, then waits
        for the executor's threads) would drop the result again. None when it released them; a result kept before
        the cancel is released by the cancelled provision (_ProvisionHandoff).
        """
        pending = self._provision_container_sync(session_id)
        if handoff.keep(pending):
            return pending
        self._release_cancelled_provision(pending)
        return None

    def _release_cancelled_provision(self, pending: PendingBrowserProvision) -> None:
        try:
            self._cleanup_pending_container(pending)
        except Exception as exc:  # its caller is gone, so this is logged, not raised
            logger.warning(
                "Could not release browser container %s after a cancelled provision: %s",
                pending.container_name,
                error_text_for_log(exc),
            )

    async def _report_abandoned_provision(
        self, provisioning: asyncio.Future[PendingBrowserProvision | None], session_id: str
    ) -> None:
        """Wait for a cancelled provision's worker thread, which releases what it makes, and log its failure."""
        try:
            await provisioning
        except Exception as exc:  # it removed what it had made (_provision_container_sync), and its caller is gone
            logger.warning(
                "isolated session %s: provisioning failed after its create was cancelled: %s",
                session_id,
                error_text_for_log(exc),
            )

    async def release(self, runtime: IsolatedBrowserRuntime) -> None:
        with self._sandbox_lock:
            self._sandbox_states.pop(runtime.session_id, None)
        await asyncio.to_thread(self._release_sync, runtime)

    def sandbox_states(self) -> dict[str, dict[str, Any] | None]:
        """Each live isolated container's sandbox state (readiness reports them)."""
        with self._sandbox_lock:
            return dict(self._sandbox_states)

    def _browser_security(self) -> tuple[list[str], str]:
        """The container's security_opt and the BROWSER_SECCOMP_PROFILE it is told it got.

        auto and on add the seccomp profile Chromium's sandbox needs, as its JSON (the daemon reads no host path
        for a container the API creates); off applies none, so the container keeps Docker's default and the
        narrower kernel surface. Under on a missing profile refuses the session before anything is created."""
        setting = self.settings.browser_sandbox
        if setting == "off":
            return [_NO_NEW_PRIVILEGES], "builtin"
        if not self._daemon_supports_seccomp():
            # A custom profile makes such a daemon refuse to create the container ("seccomp is not enabled in your
            # kernel"), where Docker's default only warns.
            if setting == "on":
                raise RuntimeError(
                    "BROWSER_SANDBOX=on, but the Docker daemon reports no seccomp support (docker info "
                    "SecurityOptions), so Chromium's seccomp sandbox cannot run: the session was not started."
                )
            logger.warning(
                "The Docker daemon reports no seccomp support: isolated browsers start without a seccomp profile, "
                "and BROWSER_SANDBOX=auto falls back to an unsandboxed Chromium."
            )
            return [_NO_NEW_PRIVILEGES], "no-seccomp"
        path = self.settings.isolated_browser_seccomp_profile
        try:
            profile = load_seccomp_profile(path)
        except (OSError, ValueError) as exc:
            if setting == "on":
                raise RuntimeError(
                    f"BROWSER_SANDBOX=on, but the seccomp profile {path} cannot be read ({error_text(exc)}): the "
                    "session's browser could not be sandboxed, so it was not started. Restore "
                    "app/browser/seccomp/chromium-sandbox.json or set ISOLATED_BROWSER_SECCOMP_PROFILE."
                ) from exc
            logger.warning(
                "Seccomp profile %s cannot be read (%s): isolated browsers start under Docker's default profile, "
                "where Chromium's sandbox cannot run, so BROWSER_SANDBOX=auto falls back to an unsandboxed Chromium.",
                path,
                error_text_for_log(exc),
            )
            return [_NO_NEW_PRIVILEGES], "builtin"
        shipped = Path(path).resolve() == SECCOMP_PROFILE_PATH.resolve()
        return [_NO_NEW_PRIVILEGES, f"seccomp={profile}"], "auto-browser" if shipped else "custom"

    def seccomp_support_known(self) -> bool | None:
        """What docker info said about seccomp: asked at startup under docker_ephemeral (None before, or if it failed)."""
        return self._seccomp_supported

    def _daemon_supports_seccomp(self) -> bool:
        """docker info's SecurityOptions lists name=seccomp on a daemon that can apply profiles; read once."""
        if self._seccomp_supported is None:
            try:
                options = (self._ensure_context().info() or {}).get("SecurityOptions") or []
            except Exception as exc:  # the API is unreachable here; container creation will say so itself
                # Quoted and cut, as startup's WARNING writes it.
                self._seccomp_error = error_text_for_log(exc)
                logger.debug("docker info failed (%s); assuming seccomp support", error_text_for_log(exc))
                return True
            self._seccomp_supported = any(str(option).startswith("name=seccomp") for option in options)
        return self._seccomp_supported

    def _provision_container_sync(self, session_id: str) -> PendingBrowserProvision:
        # First: under BROWSER_SANDBOX=on a missing profile refuses before any network or container exists.
        security = self._browser_security()
        client = self._ensure_context()
        host_data_root = self._host_data_root or self._discover_host_data_root(client)
        self._host_data_root = host_data_root
        container_name = self._container_name(session_id)
        if self._per_session_networks:
            network_name = self._session_network_name(container_name)
        else:
            network_name = self._network_name or self._discover_network_name(client)
            self._network_name = network_name

        local_runtime_root = self._local_runtime_root(session_id)
        local_profile_dir = local_runtime_root / "profile"
        local_downloads_dir = local_runtime_root / "downloads"
        host_runtime_root = host_data_root / "browser-sessions" / session_id
        host_profile_dir = host_runtime_root / "profile"
        host_downloads_dir = host_runtime_root / "downloads"

        # The host paths name these same directories as the daemon sees them (the
        # browser writes its endpoint file into the bind, and the controller reads
        # it here), so the dirs are made here only, and the host paths go to the
        # daemon only. In a container the host path is not the controller's to
        # touch: Linux CI's /home/runner/work/.../data is absent, and one under
        # /root (a compose run from /root/auto-browser) cannot even be stat'ed by
        # a controller that is not root.
        local_profile_dir.mkdir(parents=True, exist_ok=True)
        local_downloads_dir.mkdir(parents=True, exist_ok=True)

        network = None
        controller_id: str | None = None
        try:
            if self._per_session_networks:
                # Fail closed before anything exists on the daemon: without the
                # controller on the session network it cannot reach the browser.
                controller_id = str(self._get_controller_container(client).id)
                self._remove_stale_container(client, container_name)
                self._remove_stale_session_network(client, network_name, session_id, controller_id)
                network = self._create_session_network(client, network_name, session_id)
                # Before the controller joins it: from then on its peers can reach the API. Without
                # its subnet they could not be refused, so the session fails closed instead.
                if not self._track_session_subnets(network):
                    raise RuntimeError(
                        f"Session network {network_name} reports no subnet, so the controller could not refuse "
                        "requests from it; the session was not started. Check the daemon's IPAM configuration."
                    )
                # Join before the container starts: the controller reaches it by
                # name (ws://<name>:9223, autossh to <name>:6080) through Docker
                # DNS on this network.
                self._join_session_network(client, network, controller_id)
            return self._run_container_sync(
                client,
                session_id,
                network_name=network_name,
                network_owned=network is not None,
                host_profile_dir=host_profile_dir,
                host_downloads_dir=host_downloads_dir,
                local_profile_dir=local_profile_dir,
                local_downloads_dir=local_downloads_dir,
                security=security,
            )
        except BaseException:
            # No runtime exists to release, so release() will never run for
            # this id. containers.run is create + start: a failed start leaves a
            # created container behind, and it holds the network's endpoint.
            container_problem = self._remove_stale_container(client, container_name)
            if network is not None:
                self._remove_session_network(network, session_id, controller_id)
            if container_problem is None:
                self._remove_runtime_dirs(session_id, client=client)
            else:
                # CB1-6, as R-12 on release: the container may still run with the profile and downloads mounted,
                # so they stay, as the startup sweep leaves a container's that it could not remove. A lookup that
                # failed (an unreachable daemon) cannot tell whether one was ever created, so they stay then too.
                logger.warning(
                    "Keeping %s: browser container %s %s", local_runtime_root, container_name, container_problem
                )
            raise

    def _join_session_network(self, client, network, controller_id: str) -> None:
        """Connect the controller to a session network without letting it become the default gateway.

        Docker picks a container's default-gateway endpoint among its networks (gw-priority, then the network
        name, lower first) and publishes the container's ports on it. A session network is an ordinary bridge, so
        one whose name sorts first took the gateway while the request that created it was in flight, cutting
        that request's connection. GwPriority -1 (Engine 28, API 1.48) keeps the controller's own networks
        (priority 0) ahead. docker-py's connect_container_to_network cannot send it, so the same request is
        posted through the low-level client.
        """
        api = client.api
        if not self._gw_priority_supported(client):
            self._warn_gateway_hazard(network.name)
        body = {"Container": controller_id, "EndpointConfig": {"GwPriority": GATEWAY_PRIORITY_OF_SESSION_NETWORKS}}
        response = api._post_json(api._url("/networks/{0}/connect", network.id), data=body)
        api._raise_for_status(response)

    def _gw_priority_supported(self, client) -> bool:
        """Whether the daemon, and the API version this client speaks, honour GwPriority (read once)."""
        with self._gw_lock:
            if self._gw_priority_ok is None:
                try:
                    versions = [str(client.version()["ApiVersion"])]
                    pinned = getattr(client.api, "_version", None)
                    if isinstance(pinned, str):
                        versions.append(pinned)
                    self._gw_priority_ok = all(_api_version(v) >= GW_PRIORITY_MIN_API_VERSION for v in versions)
                except Exception as exc:
                    # The answer only decides whether to warn; GwPriority is sent either way, so a version that
                    # cannot be read never fails a session. Assumed supported, which drops only the warning.
                    logger.debug(
                        "could not read the Docker API version (%s); assuming GwPriority is honoured",
                        error_text_for_log(exc),
                    )
                    self._gw_priority_ok = True
            return self._gw_priority_ok

    def _warn_gateway_hazard(self, session_network_name: str) -> None:
        """One WARNING per controller start, at the first isolated provision on a daemon without GwPriority.

        Whatever the names: Docker also weighs a network's other properties, so the gateway (and the published
        port) can move even when the session network sorts after the controller's. When it sorts first, the
        warning names that order problem and how to avoid it.
        """
        with self._gw_lock:
            if self._gw_hazard_warned:
                return
            self._gw_hazard_warned = True
            # The controller's own networks only: after a restart-policy restart the cached attrs still list the
            # session networks it had joined, which sort lowest in exactly this hazard and would hide it.
            session_prefix = f"{self.settings.isolated_browser_container_prefix}-"
            attached = (self._controller_container.attrs.get("NetworkSettings") or {}).get("Networks") or {}
            own = sorted(name for name in attached if not (name.startswith(session_prefix) and name.endswith("-net")))
        if not own or session_network_name >= own[0]:
            logger.warning(
                "GwPriority is not honoured (the Docker daemon's API, or the API version this client speaks, is "
                "below 1.48), so the controller joins session network %s without it. Its name does not sort before "
                "the controller's own networks, but this check compares network names only, and Docker also weighs "
                "a network's other properties: the controller's default gateway, and its published ports, can still "
                "move to a session network, which cuts the request that creates a session. Use Docker Engine 28 or "
                "later.",
                session_network_name,
            )
            return
        logger.warning(
            "GwPriority is not honoured (the Docker daemon's API, or the API version this client speaks, is below "
            "1.48), so the controller joins session network %s without it, and that name sorts before %s, a "
            "network the controller is on. Docker then moves the controller's default gateway, and its published "
            "ports, to the session network: the request that creates a session can be cut, and the published port "
            "stops answering. Use Docker Engine 28 or later, or set ISOLATED_BROWSER_CONTAINER_PREFIX to a prefix "
            "that sorts after %s. This check compares network names only, so the gateway can move even when the "
            "names sort the other way (Docker also weighs a network's other properties).",
            session_network_name,
            own[0],
            own[0],
        )

    def _container_name(self, session_id: str) -> str:
        return f"{self.settings.isolated_browser_container_prefix}-{session_id}"

    @staticmethod
    def _session_network_name(container_name: str) -> str:
        return f"{container_name}-net"

    def _remove_stale_container(self, client, container_name: str) -> str | None:
        """Remove a container by name, best effort, on a path that may be reporting another failure already.

        None when no such container is left; otherwise what went wrong ("could not be looked up", "could not be
        removed"), so the container may still exist (and run, with the session's profile mounted). Either failure
        is logged at WARNING with the daemon's reason (W2-17: a failed removal was DEBUG only)."""
        try:
            existing = self._safe_get_container(client, container_name)
        except Exception as exc:
            logger.warning("Could not look up a stale container %s: %s", container_name, error_text_for_log(exc))
            return "could not be looked up"
        if existing is None:
            return None
        try:
            existing.remove(force=True)
        except Exception as exc:
            logger.warning("Could not remove stale container %s: %s", container_name, error_text_for_log(exc))
            return "could not be removed"
        return None

    def _create_session_network(self, client, network_name: str, session_id: str):
        try:
            # Not internal: the browser needs egress, and Docker does not publish
            # ports (noVNC 6080) from an internal network. No check_duplicate:
            # deprecated in API 1.44, and the daemon now always refuses a
            # duplicate name.
            return client.networks.create(
                network_name,
                driver="bridge",
                labels=_session_labels(session_id),
                internal=False,
            )
        except Exception as exc:
            if _ADDRESS_POOL_EXHAUSTED in error_text(exc).lower():
                raise RuntimeError(
                    f"Docker has no free address pool for the session network {network_name}: every isolated "
                    "session gets its own bridge network, and the daemon's default pools allow about 30. Close "
                    "sessions, remove leftover networks (label auto-browser.managed=true), or widen "
                    '"default-address-pools" in the daemon\'s daemon.json.'
                ) from exc
            # The daemon answers 409 Conflict ("network with name ... already exists"). A
            # leftover of this session id carrying our labels was already removed, so this
            # one belongs to someone else and is never removed here.
            if getattr(exc, "status_code", None) == 409 or "already exists" in error_text(exc).lower():
                raise RuntimeError(
                    f"A Docker network named {network_name} already exists and is not a session network of this "
                    "controller (it lacks the auto-browser.managed and auto-browser.session_id labels), so it is "
                    f"left alone. If it is a leftover, remove it (docker network rm {network_name}); otherwise "
                    "set ISOLATED_BROWSER_CONTAINER_PREFIX to a prefix no other network on this daemon uses."
                ) from exc
            raise

    def _remove_stale_session_network(self, client, network_name: str, session_id: str, controller_id: str) -> None:
        """Remove a same-name network a previous run of this session id left.

        Only one that carries this session's labels: a foreign network with the
        same name is left alone, and networks.create then refuses the duplicate.
        """
        network = self._safe_get_network(client, network_name)
        if network is None or not self._is_session_network(network, session_id):
            return
        self._remove_session_network(network, session_id, controller_id)

    def _remove_session_network(self, network, session_id: str, controller_id: str | None) -> None:
        """Disconnect the controller from this session's network, then remove it.

        Never raises: like the rest of release, every step logs and continues.
        """
        name = getattr(network, "name", "<unknown>")
        if controller_id:
            try:
                network.disconnect(controller_id, force=True)
            except Exception as exc:
                logger.warning(
                    "Could not disconnect the controller from session network %s: %s", name, error_text_for_log(exc)
                )
            else:
                # Its peers can no longer reach the controller on it.
                self._forget_session_subnets(network)
        if not self._is_session_network(network, session_id):
            logger.warning("Not removing network %s: it does not carry session %s's labels", name, session_id)
            return
        try:
            network.remove()
        except Exception as exc:
            logger.warning("Could not remove session network %s: %s", name, error_text_for_log(exc))
            return
        self._forget_session_subnets(network)

    @staticmethod
    def _is_session_network(network, session_id: str) -> bool:
        labels = (getattr(network, "attrs", None) or {}).get("Labels") or {}
        return labels.get(_MANAGED_LABEL) == "true" and labels.get(_SESSION_ID_LABEL) == session_id

    def _run_container_sync(
        self,
        client,
        session_id: str,
        *,
        network_name: str,
        network_owned: bool,
        host_profile_dir: PurePath,
        host_downloads_dir: PurePath,
        local_profile_dir: Path,
        local_downloads_dir: Path,
        security: tuple[list[str], str] | None = None,
    ) -> PendingBrowserProvision:
        security_opt, seccomp_profile = security or self._browser_security()
        container_name = self._container_name(session_id)
        self._remove_stale_container(client, container_name)

        resource_kwargs: dict[str, Any] = {}
        if self.settings.isolated_browser_mem_limit:
            resource_kwargs["mem_limit"] = self.settings.isolated_browser_mem_limit
        if self.settings.isolated_browser_pids_limit > 0:
            resource_kwargs["pids_limit"] = self.settings.isolated_browser_pids_limit
        if self.settings.isolated_browser_cpus > 0:
            resource_kwargs["nano_cpus"] = int(self.settings.isolated_browser_cpus * 1_000_000_000)

        environment = {
            "BROWSER_WIDTH": str(self.settings.default_viewport_width),
            "BROWSER_HEIGHT": str(self.settings.default_viewport_height),
            "BROWSER_WS_ENDPOINT_FILE": "/data/profile/browser-ws-endpoint.txt",
            "PLAYWRIGHT_SERVER_HOST": "0.0.0.0",
            "PLAYWRIGHT_SERVER_PORT": "9223",
            "PLAYWRIGHT_SERVER_ADVERTISED_HOST": container_name,
            "BROWSER_SANDBOX": self.settings.browser_sandbox,
            # Which profile it got, so a fallback names the right cause (browser-node/sandbox.mjs).
            "BROWSER_SECCOMP_PROFILE": seccomp_profile,
        }
        # Always a fresh password of its own, never the operator's VNC_PASSWORD:
        # the container can read whatever it is given, and that one guards the
        # shared browser-node.
        vnc_password = _new_vnc_password()
        environment["VNC_PASSWORD"] = vnc_password
        # noVNC in the container only accepts its own page on a loopback name or
        # a listed host (a DNS-rebinding guard), and the takeover URL for this
        # container uses ISOLATED_TAKEOVER_HOST, or the tunnel's public host once the session has a tunnel.
        allowed_hosts = [self.settings.isolated_takeover_host]
        if self.settings.isolated_tunnel_enabled:
            tunnel_host = self.settings.isolated_tunnel_public_host or self.settings.isolated_tunnel_host
            if tunnel_host and tunnel_host not in allowed_hosts:
                allowed_hosts.append(tunnel_host)
        environment["NOVNC_ALLOWED_HOSTS"] = " ".join(allowed_hosts)

        container = client.containers.run(
            self.settings.isolated_browser_image,
            name=container_name,
            detach=True,
            network=network_name,
            shm_size="2g",
            cap_drop=["ALL"],
            cap_add=list(_BROWSER_NODE_CAP_ADD),
            # setpriv drops privileges by syscall, so no-new-privileges (which
            # only blocks gains across execve) leaves it working. Plus, unless
            # BROWSER_SANDBOX=off, the seccomp profile Chromium's sandbox needs.
            security_opt=security_opt,
            environment=environment,
            volumes={
                str(host_profile_dir): {"bind": "/data/profile", "mode": "rw"},
                str(host_downloads_dir): {"bind": "/data/downloads", "mode": "rw"},
            },
            ports={
                "6080/tcp": (self.settings.isolated_browser_bind_host, None),
            },
            labels=_session_labels(session_id),
            **resource_kwargs,
        )

        ws_endpoint_file = local_profile_dir / "browser-ws-endpoint.txt"
        return PendingBrowserProvision(
            session_id=session_id,
            container_name=container_name,
            network_name=network_name,
            browser_node_name=container_name,
            local_profile_dir=local_profile_dir,
            local_downloads_dir=local_downloads_dir,
            ws_endpoint_file=ws_endpoint_file,
            container=container,
            network_owned=network_owned,
            vnc_password=vnc_password,
        )

    def _release_sync(self, runtime: IsolatedBrowserRuntime) -> None:
        client = self._ensure_context()
        problem, cause, stranded = self._release_container(client, runtime)
        if runtime.network_owned:
            try:
                self._release_session_network(client, runtime, stranded=stranded)
            except Exception as exc:
                if problem is None:
                    raise
                # The container's failure is the one reported (R5C-10); the network's is logged beside it.
                logger.warning(
                    "Could not release session network %s: %s", runtime.network_name, error_text_for_log(exc)
                )
        if problem is not None:
            # The container may still run with the profile and downloads mounted: emptying them under it is not a
            # release. They stay, as the startup sweep leaves a container's that it could not remove.
            logger.warning(
                "Keeping %s: browser container %s %s",
                self._local_runtime_root(runtime.session_id),
                runtime.container_name,
                problem,
            )
            raise RuntimeError(f"browser container {runtime.container_name} {problem}") from cause
        if not self.settings.isolated_browser_keep_containers:
            # Also when the container is already gone (docker rm, a crashed
            # daemon): its profile directory, cookies included, is still here.
            self._remove_runtime_dirs(runtime.session_id, client=client)

    def _release_container(self, client, runtime: IsolatedBrowserRuntime) -> tuple[str | None, Exception | None, Any]:
        """Stop the session's browser container and, unless containers are kept, remove it.

        (None, None, None) when it is gone, or stopped and kept. Otherwise what went wrong ("could not be looked
        up", "could not be stopped", "could not be removed"), so the container may still run; the daemon's error; and
        the container when it still holds an endpoint on the session network. Each failure is logged at WARNING with
        the daemon's reason, and none raises, so the session network's release is still attempted.
        """
        name = runtime.container_name
        try:
            container = self._safe_get_container(client, runtime.container_id) or self._safe_get_container(client, name)
        except Exception as exc:  # an unreachable daemon is not a gone container (NAV-16)
            logger.warning("Could not look up browser container %s: %s", name, error_text_for_log(exc))
            return "could not be looked up", exc, None
        if container is None:
            return None, None, None
        not_found = (docker.errors.NotFound,) if docker is not None else ()
        keep = self.settings.isolated_browser_keep_containers
        try:
            container.stop(timeout=5)
        except not_found:
            return None, None, None  # gone already
        except Exception as exc:
            if keep:
                # Nothing removes a kept container, so it may still run: a partial teardown, not a release (R5C-4).
                logger.warning("Could not stop browser container %s: %s", name, error_text_for_log(exc))
                return "could not be stopped", exc, None
            logger.debug(
                "Could not stop browser container %s: %s", name, error_text_for_log(exc)
            )  # the forced removal below stops it
        if keep:
            return None, None, None
        try:
            container.remove(force=True)
        except not_found:
            return None, None, None  # gone already: nothing holds the profile
        except Exception as exc:
            logger.warning("Could not remove browser container %s: %s", name, error_text_for_log(exc))
            return "could not be removed", exc, container
        return None, None, None

    def _release_session_network(self, client, runtime: IsolatedBrowserRuntime, *, stranded: Any = None) -> None:
        """Leave this session's network, and remove it unless containers are kept.

        The tunnel and the Playwright connection are already closed by now
        (sessions.py tears them down before the runtime). With keep_containers
        the network stays for the kept container, but the controller still
        leaves it, or it would stay attached to every session ever opened.

        `stranded` is the session's browser container when removing it failed:
        its endpoint would block the network removal, and the network (and its
        address-pool slot) would leak until the next startup sweep, so it is
        force-disconnected first.
        """
        network = self._safe_get_network(client, runtime.network_name)
        if network is None:
            return
        controller_id = self._controller_id_or_none(client)
        if self.settings.isolated_browser_keep_containers:
            if controller_id:
                try:
                    network.disconnect(controller_id, force=True)
                except Exception as exc:
                    logger.warning(
                        "Could not disconnect the controller from session network %s: %s",
                        runtime.network_name,
                        error_text_for_log(exc),
                    )
                else:
                    self._forget_session_subnets(network)
            return
        if stranded is not None and self._is_session_network(network, runtime.session_id):
            try:
                network.disconnect(getattr(stranded, "id", stranded), force=True)
            except Exception as exc:
                logger.warning(
                    "Could not disconnect browser container %s from session network %s: %s",
                    runtime.container_name,
                    runtime.network_name,
                    error_text_for_log(exc),
                )
        self._remove_session_network(network, runtime.session_id, controller_id)

    def _remove_runtime_dirs(self, session_id: str, *, client: Any = None) -> None:
        """Delete the per-session profile and downloads tree.

        Only the container was ever removed on release. Each isolated session
        leaves behind a full Chromium profile — tens to hundreds of megabytes —
        and nothing cleaned it: MaintenanceService sweeps only the artifact,
        upload and auth roots. On a long-lived host that is unbounded growth
        with no signal until the volume fills mid-session.

        profile/ and downloads/ belong to the browser user (browser-node's
        entrypoint chowns them), so a controller that is not root cannot delete
        their contents: they are emptied first as that user, by a helper
        container, and anything that still remains is a WARNING with its path,
        never silently ignored.
        """
        if not _SESSION_DIR_NAME.fullmatch(session_id or "") or session_id in {".", ".."}:
            # One plain path component only: an id like 'a/../b' resolves inside the runtime root, but names b.
            logger.warning(
                "Refusing to remove the runtime dir of session %s: not a plain directory name",
                quoted_for_log(session_id),
            )
            return
        runtime_root = self._local_runtime_root(session_id)
        try:
            # Checked with lstat, never resolve(): browser-sessions/<id> must be a real directory directly in the
            # runtime root, not a symlink the browser user (who owns its contents) or anyone else planted (D5).
            try:
                root_st = os.lstat(runtime_root)
            except FileNotFoundError:
                return
            if not stat.S_ISDIR(root_st.st_mode):
                logger.warning("Refusing to remove %s: not a real directory (a symlink or a file)", runtime_root)
                return
            resolved = runtime_root
            if client is not None and self._has_browser_files(resolved):
                if self._real_browser_dirs(resolved):
                    # The helper's host path is built from the validated id, never from a resolved path.
                    self._empty_as_browser_user(client, session_id, Path(session_id))
            failures: list[str] = []
            # Each quoted and cut: an entry here is the browser's, by a name the controller did not choose, and the
            # error's text repeats it.
            shutil.rmtree(
                resolved,
                onerror=lambda _func, path, exc: failures.append(
                    f"{quoted_for_log(path)}: {error_text_for_log(exc[1])}"
                ),
            )
            if resolved.exists():
                left = sum(1 for _ in resolved.rglob("*"))
                logger.warning(
                    "Could not remove the isolated session dir %s: %d entries left (first: %s). It may hold the "
                    "session's cookies; remove it by hand.",
                    resolved,
                    left,
                    failures[0] if failures else "unknown",
                )
            else:
                logger.debug("Removed isolated session runtime dir %s", resolved)
        except Exception as exc:
            logger.warning("Could not remove runtime dir for session %s: %s", session_id, error_text_for_log(exc))

    @staticmethod
    def _real_browser_dirs(runtime_root: Path) -> bool:
        """profile/ and downloads/ are real directories or absent: a symlink there would point the helper (which mounts
        them) at whatever it names."""
        for name in ("profile", "downloads"):
            try:
                st = os.lstat(runtime_root / name)
            except FileNotFoundError:
                continue
            if not stat.S_ISDIR(st.st_mode):
                logger.warning(
                    "Not emptying %s as the browser user: %s is not a real directory (a symlink or a file)",
                    runtime_root,
                    name,
                )
                return False
        return True

    @staticmethod
    def _has_browser_files(runtime_root: Path) -> bool:
        for name in ("profile", "downloads"):
            directory = runtime_root / name
            try:
                if directory.is_dir() and any(directory.iterdir()):
                    return True
            except OSError:
                return True  # unreadable to the controller: exactly the case the helper is for
        return False

    def _empty_as_browser_user(self, client, session_id: str, relative: Path) -> None:
        """Empty profile/ and downloads/ as the browser user, after its container has stopped.

        A short --rm container from the browser image, with only those two dirs mounted, no network and no
        capabilities: Chromium writes to its profile as it exits, so this runs after the stop, and it also serves
        a session whose container is already gone (the startup orphan sweep)."""
        try:
            host_data_root = self._host_data_root or self._discover_host_data_root(client)
            self._host_data_root = host_data_root
            host_root = host_data_root / "browser-sessions" / relative
            client.containers.run(
                self.settings.isolated_browser_image,
                ["sh", "-c", "find /data/profile /data/downloads -mindepth 1 -delete"],
                user=_BROWSER_USER,
                remove=True,
                network_mode="none",
                cap_drop=["ALL"],
                security_opt=[_NO_NEW_PRIVILEGES],
                volumes={
                    str(host_root / "profile"): {"bind": "/data/profile", "mode": "rw"},
                    str(host_root / "downloads"): {"bind": "/data/downloads", "mode": "rw"},
                },
                labels={**_session_labels(session_id), _ROLE_LABEL: "cleanup"},
            )
        except Exception as exc:
            logger.warning(
                "Could not empty session %s's browser dirs as the browser user: %s", session_id, error_text_for_log(exc)
            )

    def _ensure_context(self):
        if self._client is None:
            if docker is None:
                raise RuntimeError(
                    "docker Python SDK is not installed. Install controller requirements or switch back to shared_browser_node."
                )
            if self.settings.isolated_docker_host:
                self._client = docker.DockerClient(base_url=self.settings.isolated_docker_host)
            else:
                self._client = docker.from_env()
        return self._client

    def _discover_host_data_root(self, client) -> PurePath:
        if self.settings.isolated_host_data_root:
            return _host_path(self.settings.isolated_host_data_root)
        container = self._get_controller_container(client)
        for mount in container.attrs.get("Mounts", []):
            if mount.get("Destination") == "/data" and mount.get("Source"):
                return _host_path(str(mount["Source"]))
        raise RuntimeError(
            "Could not discover the host path that backs /data for isolated browser containers. "
            "Set ISOLATED_HOST_DATA_ROOT explicitly."
        )

    def _discover_network_name(self, client) -> str:
        if self.settings.isolated_browser_network:
            return self.settings.isolated_browser_network
        container = self._get_controller_container(client)
        networks = list((container.attrs.get("NetworkSettings") or {}).get("Networks", {}).keys())
        preferred = [name for name in networks if name not in {"bridge", "host", "none"}]
        if preferred:
            return preferred[0]
        if networks:
            return networks[0]
        raise RuntimeError(
            "Could not discover a Docker network for isolated browser containers "
            "(ISOLATED_BROWSER_NETWORK_MODE=shared). Set ISOLATED_BROWSER_NETWORK explicitly."
        )

    def _get_controller_container(self, client):
        """The controller's own container on the isolation daemon (cached).

        Raises RuntimeError when there is none: a controller run on the host,
        or an ISOLATED_DOCKER_HOST that is a different daemon.
        """
        if self._controller_container is not None:
            return self._controller_container
        hint = (
            "Per-session networks (ISOLATED_BROWSER_NETWORK_MODE=per_session, the default) need the controller "
            "to run as a container on that Docker daemon, so it can join each session's network. Otherwise set "
            "ISOLATED_BROWSER_NETWORK_MODE=shared with ISOLATED_BROWSER_NETWORK, and ISOLATED_HOST_DATA_ROOT."
        )
        if not self._controller_container_id:
            raise RuntimeError(f"Not running inside Docker and no controller container ID is available. {hint}")
        try:
            container = client.containers.get(self._controller_container_id)
        except Exception as exc:
            raise RuntimeError(
                f"Could not find the controller container {self._controller_container_id!r} on the isolation "
                f"Docker daemon ({error_text(exc)}). {hint}"
            ) from exc
        self._controller_container = container
        return container

    def _controller_id_or_none(self, client) -> str | None:
        """The controller's id for disconnects during cleanup, which never raise."""
        try:
            return str(self._get_controller_container(client).id)
        except Exception as exc:
            logger.debug("Controller container lookup failed during cleanup: %s", error_text_for_log(exc))
            return self._controller_container_id or None

    async def _wait_for_ws_endpoint(self, container, endpoint_file: Path) -> str:
        for _ in range(max(1, self.settings.isolated_browser_wait_timeout_seconds * 4)):
            await asyncio.to_thread(container.reload)
            status = str(getattr(container, "status", "") or container.attrs.get("State", {}).get("Status", ""))
            if status in {"exited", "dead"}:
                # A call to the daemon, like the reload: off the event loop.
                logs = await asyncio.to_thread(self._container_logs, container)
                # A browser that refused to run unsandboxed (BROWSER_SANDBOX=on) says why in its state file, which
                # the cleanup below deletes with the profile dir: read it first.
                state = read_sandbox_state(endpoint_file.with_name(BROWSER_SANDBOX_STATE_FILENAME))
                why = f" Its sandbox state: {describe_state(state)}." if state is not None else ""
                # The log tail is the container's own output: shown, but never raw (S5#5; _container_logs cleans it).
                raise RuntimeError(
                    f"Isolated browser container {container.name} exited before Playwright endpoint was ready.{why}\n"
                    f"{logs}"
                )
            try:
                endpoint = await asyncio.to_thread(read_endpoint_file, endpoint_file)
            except EndpointFileError as exc:
                raise RuntimeError(f"Isolated browser container {container.name}: {error_text(exc)}") from None
            if endpoint:
                return endpoint
            await asyncio.sleep(0.25)
        logs = await asyncio.to_thread(self._container_logs, container)
        raise RuntimeError(f"Timed out waiting for isolated browser endpoint file {endpoint_file}. {logs}")

    def _cleanup_pending_container(self, pending: PendingBrowserProvision) -> None:
        runtime = IsolatedBrowserRuntime(
            session_id=pending.session_id,
            container_id=str(pending.container.id),
            container_name=pending.container_name,
            network_name=pending.network_name,
            browser_node_name=pending.browser_node_name,
            profile_dir=pending.local_profile_dir,
            downloads_dir=pending.local_downloads_dir,
            ws_endpoint_file=pending.ws_endpoint_file,
            ws_endpoint="",
            takeover_url="",
            novnc_port=None,
            tunnel_local_host=pending.container_name,
            tunnel_local_port=6080,
            network_owned=pending.network_owned,
        )
        self._release_sync(runtime)

    @staticmethod
    def _container_logs(container) -> str:
        """The container's last 20 log lines for an error, on one line: its own output, never raw (S5#5), whichever
        error carries it, the exit's or the timeout's (O6-1)."""
        try:
            output = container.logs(tail=20)
        except Exception:
            return "No container logs available."
        if isinstance(output, bytes):
            output = output.decode("utf-8", errors="replace")
        return _printable(str(output)).strip() or "No container logs available."

    @staticmethod
    def _extract_host_port(ports: dict[str, Any], key: str) -> int | None:
        binding = (ports.get(key) or [None])[0]
        if not binding or not binding.get("HostPort"):
            return None
        return int(binding["HostPort"])

    def _build_takeover_url(self, novnc_port: int | None, session_id: str) -> str:
        if novnc_port is None:
            raise RuntimeError("Isolated browser container did not publish a noVNC port")
        # The published port is right when the person reaches the container directly, and wrong behind a proxy
        # that serves the takeover host on 443: the URL then carries a port nothing listens on.
        configured_port = self.settings.isolated_takeover_port
        port_suffix = "" if configured_port == "none" else f":{novnc_port if configured_port == 'auto' else configured_port}"
        # {port} is the published host port whether or not the URL carries a port: a proxy that maps /vnc/<port>/
        # to the container needs it as a path segment. {session_id} tells apart two sessions whose links would
        # otherwise be identical, which is what a fixed or omitted port leaves behind.
        path = self.settings.isolated_takeover_path.format(port=novnc_port, session_id=session_id)
        return (
            f"{self.settings.isolated_takeover_scheme}://"
            f"{self.settings.isolated_takeover_host}{port_suffix}"
            f"{path}"
        )

    def _local_runtime_root(self, session_id: str) -> Path:
        return Path(self.settings.artifact_root).resolve().parent / "browser-sessions" / session_id

    @staticmethod
    def _safe_get_container(client, identifier: str):
        """The container, or None when the daemon says there is none. Any other failure (an unreachable daemon, an
        API error) propagates: it is not the answer "gone", and a release that took it for one removed the session's
        directories while the container may still have been running."""
        try:
            return client.containers.get(identifier)
        except docker.errors.NotFound:
            return None

    @staticmethod
    def _safe_get_network(client, identifier: str):
        """As _safe_get_container, for networks."""
        try:
            return client.networks.get(identifier)
        except docker.errors.NotFound:
            return None
