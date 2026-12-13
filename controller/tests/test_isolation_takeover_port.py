"""The takeover URL an isolated session hands out can leave out, or replace, the published noVNC port.

Behind a reverse proxy that serves the takeover host on its own port, the published host port is one the proxy
does not serve: the link agents pass to the person times out. ISOLATED_TAKEOVER_PORT=none drops the port, a number
replaces it, and auto, the default, keeps it.

A dropped or fixed port leaves every isolated session's link with the same address, so a proxy cannot tell the
sessions apart: ISOLATED_TAKEOVER_PATH can carry {port} (always the published host port) and {session_id} so each
session's link routes to its own container.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.config import Settings
from app.session_isolation import DockerBrowserNodeProvisioner
from app.session_tunnel import IsolatedSessionTunnelBroker
from tests.test_session_isolation import FakeDockerClient, FakeDockerContainer

PROXIED_PATH = "/vnc/{port}/vnc.html?autoconnect=true&resize=scale"


class TakeoverPortTests(unittest.IsolatedAsyncioTestCase):
    async def takeover_url(self, session_id: str = "session-port", **overrides: str) -> str:
        with tempfile.TemporaryDirectory() as tempdir:
            data_root = Path(tempdir) / "data"
            data_root.mkdir()
            settings = Settings(
                _env_file=None,
                ARTIFACT_ROOT=str(data_root / "artifacts"),
                ISOLATED_TAKEOVER_HOST="vnc.example.com",
                ISOLATED_TAKEOVER_SCHEME="https",
                **overrides,
            )
            controller = FakeDockerContainer(
                container_id="controller-id",
                name="controller",
                attrs={
                    "Mounts": [{"Destination": "/data", "Source": str(data_root)}],
                    "NetworkSettings": {"Networks": {"auto-browser_default": {}}},
                },
            )
            provisioner = DockerBrowserNodeProvisioner(settings, client=FakeDockerClient(controller))
            provisioner._controller_container_id = controller.id
            runtime = await provisioner.provision(session_id)
            return runtime.takeover_url

    # The fake Docker client publishes every container's noVNC (6080) on host port 16080.

    async def test_auto_keeps_the_published_port(self) -> None:
        # Unset, auto in any case, or empty.
        for overrides in ({}, {"ISOLATED_TAKEOVER_PORT": " AUTO "}, {"ISOLATED_TAKEOVER_PORT": ""}):
            with self.subTest(**overrides):
                url = await self.takeover_url(**overrides)
                self.assertEqual(url, "https://vnc.example.com:16080/vnc.html?autoconnect=true&resize=scale")

    async def test_none_drops_the_port_for_a_proxy_on_443(self) -> None:
        for value in ("none", " None "):
            with self.subTest(value=value):
                url = await self.takeover_url(ISOLATED_TAKEOVER_PORT=value)
                self.assertEqual(url, "https://vnc.example.com/vnc.html?autoconnect=true&resize=scale")

    async def test_a_number_replaces_the_published_port(self) -> None:
        for value in ("8443", " 08443 "):
            with self.subTest(value=value):
                url = await self.takeover_url(ISOLATED_TAKEOVER_PORT=value)
                self.assertEqual(url, "https://vnc.example.com:8443/vnc.html?autoconnect=true&resize=scale")

    async def test_a_template_can_route_a_session_through_a_path(self) -> None:
        # {port} is the published port, whatever port the URL itself carries.
        routed = "/vnc/16080/vnc.html?autoconnect=true&resize=scale"
        for port, origin in (("none", "https://vnc.example.com"), ("8443", "https://vnc.example.com:8443")):
            with self.subTest(port=port):
                url = await self.takeover_url(ISOLATED_TAKEOVER_PORT=port, ISOLATED_TAKEOVER_PATH=PROXIED_PATH)
                self.assertEqual(url, origin + routed)

    async def test_a_template_can_carry_the_session_id(self) -> None:
        path = "/vnc/{session_id}/vnc.html?autoconnect=true&resize=scale"
        first = await self.takeover_url(
            session_id="session-a", ISOLATED_TAKEOVER_PORT="none", ISOLATED_TAKEOVER_PATH=path
        )
        second = await self.takeover_url(
            session_id="session-b", ISOLATED_TAKEOVER_PORT="none", ISOLATED_TAKEOVER_PATH=path
        )
        self.assertEqual(first, "https://vnc.example.com/vnc/session-a/vnc.html?autoconnect=true&resize=scale")
        self.assertNotEqual(first, second)

    async def test_a_bare_path_with_no_port_or_a_fixed_port_gives_every_session_one_address(self) -> None:
        # What the placeholders are for.
        for port in ("none", "8443"):
            with self.subTest(port=port):
                first = await self.takeover_url(session_id="session-a", ISOLATED_TAKEOVER_PORT=port)
                second = await self.takeover_url(session_id="session-b", ISOLATED_TAKEOVER_PORT=port)
                self.assertEqual(first, second)

    async def test_a_path_without_a_leading_slash_gets_one(self) -> None:
        # Without it the path would run into the host's name when the URL carries no port.
        url = await self.takeover_url(ISOLATED_TAKEOVER_PORT="none", ISOLATED_TAKEOVER_PATH="vnc.html?autoconnect=true")
        self.assertEqual(url, "https://vnc.example.com/vnc.html?autoconnect=true")

    async def test_a_doubled_brace_is_a_literal_brace(self) -> None:
        url = await self.takeover_url(ISOLATED_TAKEOVER_PORT="none", ISOLATED_TAKEOVER_PATH="/vnc.html?x={{y}}")
        self.assertEqual(url, "https://vnc.example.com/vnc.html?x={y}")

    def test_an_unknown_placeholder_is_rejected_at_startup(self) -> None:
        # The whole name counts: an attribute or an index of a known one is another placeholder.
        for path in ("/vnc/{container}/vnc.html", "/vnc/{port.real}/vnc.html", "/vnc/{port[0]}/vnc.html", "/vnc/{}/"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                Settings(_env_file=None, ISOLATED_TAKEOVER_PATH=path)

    def test_an_unpaired_brace_is_rejected_at_startup(self) -> None:
        for path in ("/vnc/{port/vnc.html", "/vnc/port}/vnc.html"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                Settings(_env_file=None, ISOLATED_TAKEOVER_PATH=path)

    def test_a_placeholder_with_a_format_spec_or_a_conversion_is_rejected_at_startup(self) -> None:
        # A spec can hold a placeholder of its own, which the name check does not see and the first session would
        # fail on; any other spec or conversion could change the port or the id in the link.
        for path in ("/vnc/{port:{width}}/vnc.html", "/vnc/{port:>8}/vnc.html", "/vnc/{session_id!r}/vnc.html"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                Settings(_env_file=None, ISOLATED_TAKEOVER_PATH=path)

    def test_an_invalid_port_is_rejected_at_startup(self) -> None:
        for port in ("http", "omit", "0", "65536", "²"):
            with self.subTest(port=port), self.assertRaisesRegex(ValueError, "ISOLATED_TAKEOVER_PORT must be"):
                Settings(_env_file=None, ISOLATED_TAKEOVER_PORT=port)


class TakeoverPathWithATunnelTests(unittest.IsolatedAsyncioTestCase):
    """A session tunnel forwards straight to the container's noVNC, with no proxy to route by the path."""

    def broker(self, root: Path, path: str) -> IsolatedSessionTunnelBroker:
        for name in ("id_ed25519", "known_hosts"):
            (root / name).write_text("dummy", encoding="utf-8")
        settings = Settings(
            _env_file=None,
            ISOLATED_TUNNEL_ENABLED="true",
            ISOLATED_TUNNEL_HOST="bastion.example.com",
            ISOLATED_TUNNEL_USER="tunnel",
            ISOLATED_TUNNEL_KEY_PATH=str(root / "id_ed25519"),
            ISOLATED_TUNNEL_KNOWN_HOSTS_PATH=str(root / "known_hosts"),
            ISOLATED_TUNNEL_INFO_ROOT=str(root / "tunnels"),
            ISOLATED_TAKEOVER_PATH=path,
        )
        return IsolatedSessionTunnelBroker(settings)

    async def test_a_placeholder_is_refused_when_the_tunnel_starts(self) -> None:
        for path in (PROXIED_PATH, "/vnc/{session_id}/vnc.html"):
            with self.subTest(path=path), tempfile.TemporaryDirectory() as tempdir:
                with self.assertRaisesRegex(RuntimeError, "ISOLATED_TAKEOVER_PATH"):
                    await self.broker(Path(tempdir), path).startup()

    async def test_a_path_without_placeholders_starts_and_is_the_tunnel_links_path(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            broker = self.broker(Path(tempdir), "vnc.html?autoconnect=true")
            await broker.startup()
            tunnel = broker._build_tunnel("session-a", remote_port=16181, local_host="browser-a", local_port=6080)
            self.assertEqual(tunnel.public_takeover_url, "http://bastion.example.com:16181/vnc.html?autoconnect=true")

    async def test_a_doubled_brace_comes_out_single_as_in_the_direct_link(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            broker = self.broker(Path(tempdir), "/vnc.html?x={{y}}")
            await broker.startup()
            tunnel = broker._build_tunnel("session-a", remote_port=16181, local_host="browser-a", local_port=6080)
            self.assertEqual(tunnel.public_takeover_url, "http://bastion.example.com:16181/vnc.html?x={y}")


if __name__ == "__main__":
    unittest.main()
