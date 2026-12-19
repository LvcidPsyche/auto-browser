#!/usr/bin/env python3
"""Verify that a managed browser session reports navigator.webdriver === true.

Serves a minimal local HTML page inside the session's browser container on
localhost (allowed by default ALLOWED_HOSTS), navigates to it through the
controller API, and asserts that the observed page title reports
``webdriver=true``. Works against both ``shared_browser_node`` (doctor stack)
and ``docker_ephemeral`` (isolated session stack). Never prints the token.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

API = f"http://127.0.0.1:{os.environ.get('API_PORT', '8000')}"
PORT = 8098
PROBE_DIR = "/tmp/wdprobe"  # noqa: S108 - inside the browser container, not on the host
PROBE_HTML = (
    '<!doctype html><html><head><meta charset="utf-8"><title>pending</title>'
    '<script>document.title = "webdriver=" + String(navigator.webdriver);</script>'
    "</head><body>ok</body></html>"
)


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirects)


def _run(cmd: list[str], *, check: bool = True) -> str:
    result = subprocess.run(cmd, capture_output=True, text=True)
    if check and result.returncode != 0:
        raise SystemExit(f"FAIL: {' '.join(cmd)}: {result.stderr.strip()}")
    return result.stdout


def api(method: str, path: str, body: dict | None = None) -> tuple[int, object]:
    token = os.environ.get("API_BEARER_TOKEN", "").strip()
    if not token:
        token = Path("data/api-token").read_text(encoding="utf-8").strip()
    request = urllib.request.Request(  # noqa: S310 - local controller API endpoint
        API + path,
        method=method,
        headers={"Authorization": f"Bearer {token}"},
    )
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        request.add_header("Content-Type", "application/json")
    try:
        with DIRECT.open(request, data=data, timeout=120) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(errors="replace")[:200]


def main() -> int:
    status, session = api("POST", "/sessions", {"name": "automation-signal-smoke"})
    if status != 200 or not isinstance(session, dict):
        print(f"FAIL: create session: HTTP {status} {session}")
        return 1

    sid = session["id"]
    isolation = session.get("isolation") if isinstance(session.get("isolation"), dict) else {}
    mode = isolation.get("mode", "shared_browser_node")
    runtime = isolation.get("runtime") if isinstance(isolation.get("runtime"), dict) else {}
    container = runtime.get("container_name") if mode == "docker_ephemeral" else None

    def exec_browser(*args: str, detach: bool = False, check: bool = True) -> str:
        if container:
            cmd = ["docker", "exec", *(["-d"] if detach else []), container, *args]
        else:
            cmd = ["docker", "compose", "exec", *(["-d"] if detach else []), "-T", "browser-node", *args]
        return _run(cmd, check=check)

    try:
        exec_browser(
            "python3",
            "-I",
            "-c",
            (
                "import pathlib, sys; "
                "p = pathlib.Path(sys.argv[1]); "
                "p.mkdir(parents=True, exist_ok=True); "
                "(p / 'probe.html').write_text(sys.argv[2], encoding='utf-8')"
            ),
            PROBE_DIR,
            PROBE_HTML,
        )
        exec_browser(
            "python3",
            "-m",
            "http.server",
            str(PORT),
            "--bind",
            "127.0.0.1",
            "--directory",
            PROBE_DIR,
            detach=True,
        )
        probe_url = f"http://127.0.0.1:{PORT}/probe.html"
        ready = False
        for _ in range(20):
            check_out = exec_browser(
                "python3",
                "-I",
                "-c",
                (
                    "import sys, urllib.request; "
                    "resp = urllib.request.urlopen(sys.argv[1], timeout=1); "
                    "print(resp.status)"
                ),
                probe_url,
                check=False,
            )
            if check_out.strip() == "200":
                ready = True
                break
            time.sleep(0.25)
        if not ready:
            print(f"FAIL: in-container probe server did not become ready at {probe_url}")
            return 1

        nav_status, nav_body = api(
            "POST",
            f"/sessions/{sid}/actions/navigate",
            {"url": f"http://localhost:{PORT}/probe.html"},
        )
        if nav_status != 200:
            print(f"FAIL: navigate to probe page: HTTP {nav_status} {nav_body}")
            return 1

        obs_status, obs_body = api("GET", f"/sessions/{sid}/observe?preset=text")
        if obs_status != 200 or not isinstance(obs_body, dict):
            print(f"FAIL: observe probe page: HTTP {obs_status} {obs_body}")
            return 1

        title = obs_body.get("title")
        print(f"observed title={title!r} (mode={mode})")
        if title != "webdriver=true":
            print(f"FAIL: expected page title 'webdriver=true', got {title!r}")
            return 1
        print(f"OK: managed browser session reports navigator.webdriver === true ({mode})")
        return 0
    finally:
        api("DELETE", f"/sessions/{sid}")
        if not container:
            exec_browser("pkill", "-f", f"http.server {PORT}", check=False)


if __name__ == "__main__":
    sys.exit(main())
