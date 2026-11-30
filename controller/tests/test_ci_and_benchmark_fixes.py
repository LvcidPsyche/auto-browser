"""Regression tests for PR 5 (7b-1 docker-publish workflow, stale Playwright pin check, benchmark/eval fixes)."""

from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import yaml

from app.agent_eval import AgentEvalCase, AgentEvalSpec, ControllerEvalClient

_REPO = Path(__file__).resolve().parents[2]
_SCRIPTS = _REPO / "scripts"
_WEBARENA = _REPO / "benchmarks" / "webarena"
_ADAPTERS = _REPO / "benchmarks" / "adapters"
for _p in (_SCRIPTS, _WEBARENA, _ADAPTERS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


class DockerPublishWorkflowTests(unittest.TestCase):
    def test_pull_request_job_is_read_only_and_dispatch_is_gated(self) -> None:
        wf_path = _REPO / ".github" / "workflows" / "docker-publish.yml"
        if not wf_path.is_file():
            self.skipTest("workflows not shipped in controller image")
        wf = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
        self.assertEqual(wf.get("permissions"), {"contents": "read"})
        jobs = wf["jobs"]
        self.assertIn("build-pr", jobs)
        self.assertIn("images", jobs)
        self.assertNotEqual(jobs["build-pr"]["name"], jobs["images"]["name"])
        self.assertEqual(jobs["build-pr"]["permissions"], {"contents": "read"})
        self.assertIn("pull_request", jobs["build-pr"]["if"])
        self.assertIn("!= 'pull_request'", jobs["images"]["if"])
        # PR job must never login, push, or attest
        pr_uses = [step.get("uses", "") for step in jobs["build-pr"]["steps"]]
        self.assertFalse(any("login-action" in u or "attest-build-provenance" in u for u in pr_uses))
        # Publish job must gate workflow_dispatch on main or v* with green CI
        gate_step = next(s for s in jobs["images"]["steps"] if "workflow_dispatch" in str(s.get("if", "")))
        self.assertIn("refs/heads/main", gate_step["run"])
        self.assertIn("ci.yml/runs", gate_step["run"])


class StaleInstalledPlaywrightPinTests(unittest.TestCase):
    def test_stale_pip_and_npm_versions_fail_even_when_browsers_json_agree(self) -> None:
        try:
            import check_playwright_pins
        except ModuleNotFoundError as exc:
            self.skipTest(f"check_playwright_pins unavailable: {exc}")

        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pip_browsers = root / "site-packages" / "playwright" / "driver" / "package" / "browsers.json"
            pip_browsers.parent.mkdir(parents=True)
            entries = [
                {"name": "chromium", "revision": "1248", "browserVersion": "156.0.8078.4"},
                {"name": "chromium-headless-shell", "revision": "1248", "browserVersion": "156.0.8078.4"},
            ]
            pip_browsers.write_text(json.dumps({"browsers": entries}), encoding="utf-8")
            dist_info = root / "site-packages" / "playwright-0.0.1.dist-info"
            dist_info.mkdir(parents=True)
            (dist_info / "METADATA").write_text("Name: playwright\nVersion: 0.0.1\n", encoding="utf-8")

            nm = root / "browser-node" / "node_modules"
            (nm / "playwright-core").mkdir(parents=True)
            (nm / "playwright-core" / "browsers.json").write_text(json.dumps({"browsers": entries}), encoding="utf-8")
            (nm / "playwright-core" / "package.json").write_text(
                json.dumps({"name": "playwright-core", "version": "0.0.1"}), encoding="utf-8"
            )
            (nm / "playwright").mkdir(parents=True)
            (nm / "playwright" / "package.json").write_text(
                json.dumps({"name": "playwright", "version": "0.0.1"}), encoding="utf-8"
            )

            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = check_playwright_pins.main(
                    ["--installed", "--pip-browsers", str(pip_browsers), "--node-modules", str(nm)]
                )

            self.assertEqual(code, 1)
            self.assertIn("0.0.1", err.getvalue())
            self.assertIn("playwright-core", err.getvalue())
            self.assertNotIn("OK:", out.getvalue())

            # Non-object npm package.json must fail cleanly without an unhandled traceback
            (nm / "playwright" / "package.json").write_text("[]", encoding="utf-8")
            out2, err2 = io.StringIO(), io.StringIO()
            with redirect_stdout(out2), redirect_stderr(err2):
                code2 = check_playwright_pins.main(
                    ["--installed", "--pip-browsers", str(pip_browsers), "--node-modules", str(nm)]
                )
            self.assertEqual(code2, 1)
            self.assertIn("not a JSON object", err2.getvalue())


class BenchmarkAndEvalBugTests(unittest.TestCase):
    def test_verifier_adapter_reads_nested_auth_state_profile_name(self) -> None:
        try:
            import verifier_adapter
        except ModuleNotFoundError as exc:
            self.skipTest(f"verifier_adapter unavailable: {exc}")

        run = {
            "provider": "openai",
            "workflow_profile": "governed",
            "steps": [],
            "final_session": {
                "current_url": "https://shop.example/orders",
                "auth_state": {"profile_name": "shopper-live", "encrypted": True},
            },
        }
        adapted = verifier_adapter.to_mind2web_result(run)
        self.assertEqual(adapted["auth_profile"], "shopper-live")

    def test_webarena_stage0_uses_real_trace_route_and_never_claims_false_success(self) -> None:
        try:
            import run_stage0
        except ModuleNotFoundError as exc:
            self.skipTest(f"run_stage0 unavailable: {exc}")

        import os
        import tempfile

        from app.routes.session_diagnostics import create_session_diagnostics_router

        # Verify GET /sessions/{session_id}/trace actually exists on the controller router (not nonexistent /trace/stop)
        diag_router = create_session_diagnostics_router(manager=object(), settings=object())
        trace_routes = [
            (r.path, getattr(r, "methods", set()))
            for r in diag_router.routes
            if getattr(r, "path", "") == "/sessions/{session_id}/trace"
        ]
        self.assertTrue(any("GET" in methods for _, methods in trace_routes))

        with tempfile.TemporaryDirectory() as tmp:
            env = {"WEBARENA_EVIDENCE_ROOT": tmp, "WEBARENA_BASE_URL": "http://127.0.0.1:7770"}
            with (
                patch.dict(os.environ, env, clear=False),
                patch.object(run_stage0, "is_scorable", return_value=True),
                patch.object(run_stage0, "_execute_live", return_value=("failed", 1, "boom")),
            ):
                rc1 = run_stage0._cmd_execute()
                rc2 = run_stage0._cmd_execute()

            self.assertEqual((rc1, rc2), (1, 1))
            run_files = sorted(Path(tmp).rglob("run.json"))
            # Same-second runs allocate distinct unique directories
            self.assertEqual(len(run_files), 2)
            data = json.loads(run_files[0].read_text(encoding="utf-8"))
            self.assertEqual(data["status"], "failed")
            self.assertEqual(data["mode"], "stage0-smoke")
            self.assertEqual(data["detail"], "boom")

    def test_agent_eval_client_always_deletes_session_on_success_and_error(self) -> None:
        client = ControllerEvalClient("http://127.0.0.1:8000")
        spec = AgentEvalSpec(
            case=AgentEvalCase(id="c1", name="Case 1", goal="Test", providers=["openai"]),
            provider="openai",
            workflow_profile="fast",
        )

        # Success path
        deleted: list[str] = []
        with (
            patch.object(client, "_post", side_effect=[{"id": "sess-1"}, {"status": "done"}]),
            patch.object(client, "_delete", side_effect=deleted.append),
        ):
            res = client.run_spec(spec)
        self.assertEqual(res["status"], "done")
        self.assertEqual(deleted, ["/sessions/sess-1"])

        # Failure path still deletes the session
        deleted.clear()
        with (
            patch.object(client, "_post", side_effect=[{"id": "sess-2"}, RuntimeError("agent exploded")]),
            patch.object(client, "_delete", side_effect=deleted.append),
        ):
            with self.assertRaisesRegex(RuntimeError, "agent exploded"):
                client.run_spec(spec)
        self.assertEqual(deleted, ["/sessions/sess-2"])

    def test_fixture_live_skip_exit_code_is_distinct_from_pass_and_fail(self) -> None:
        try:
            import fixture_live
        except ModuleNotFoundError as exc:
            self.skipTest(f"fixture_live unavailable: {exc}")

        self.assertEqual(fixture_live.PASSED, 0)
        self.assertEqual(fixture_live.SKIPPED, 77)
        self.assertEqual(fixture_live.FAILED, 2)
        self.assertEqual(len({fixture_live.PASSED, fixture_live.SKIPPED, fixture_live.FAILED}), 3)
