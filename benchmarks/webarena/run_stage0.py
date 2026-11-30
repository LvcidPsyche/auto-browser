#!/usr/bin/env python
"""WebArena Stage 0 runner.

Two modes:

  validate  (default) — parse the manifest into contracts and check they are
                        well-formed. Deterministic, browser-free; safe for CI.
  execute             — materialize the evidence layout for each contract and,
                        when a pinned WebArena environment is configured, drive
                        the controller against it and save real evidence.

The lane is tracked-only: without ``environment.revision`` pinned and
``WEBARENA_BASE_URL`` set, ``execute`` writes the evidence scaffold and reports
tracked-only rather than fabricating a benchmark run.

    python benchmarks/webarena/run_stage0.py                 # validate
    python benchmarks/webarena/run_stage0.py --execute       # scaffold + tracked-only
    WEBARENA_BASE_URL=... python benchmarks/webarena/run_stage0.py --execute
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from stage0_contracts import (  # noqa: E402
    REQUIRED_EVIDENCE,
    TaskContract,
    is_scorable,
    load_contracts,
    validate_manifest,
)

DEFAULT_EVIDENCE_ROOT = Path(__file__).resolve().parent / "runs"


def _cmd_validate() -> int:
    failures = validate_manifest()
    if failures:
        print("WebArena Stage 0 manifest validation FAILED:")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    contracts = load_contracts()
    print(f"WebArena Stage 0: {len(contracts)} contracts valid; each requires {list(REQUIRED_EVIDENCE)}.")
    print(f"Scorable: {is_scorable()} (tracked-only until the environment revision is pinned).")
    return 0


_SAFE_CONTRACT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _scaffold_evidence(contract: TaskContract, run_root: Path) -> dict[str, str]:
    if not _SAFE_CONTRACT_ID.fullmatch(contract.id):
        raise ValueError(f"Unsafe contract id for evidence path: {contract.id!r}")
    plan = contract.evidence_plan(run_root)
    plan["dir"].mkdir(parents=True, exist_ok=True)
    plan["screenshots"].mkdir(parents=True, exist_ok=True)
    return {name: str(path) for name, path in plan.items()}


def _cmd_execute() -> int:
    contracts = load_contracts()
    run_root = Path(os.environ.get("WEBARENA_EVIDENCE_ROOT", str(DEFAULT_EVIDENCE_ROOT)))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_dir = run_root / f"{stamp}-{uuid.uuid4().hex[:6]}"
    base_url = os.environ.get("WEBARENA_BASE_URL", "").strip()

    plans = {c.id: _scaffold_evidence(c, run_dir) for c in contracts}
    run_dir.mkdir(parents=True, exist_ok=True)
    summary: dict[str, object] = {
        "run_dir": str(run_dir),
        "mode": "stage0-smoke",
        "base_url_configured": bool(base_url),
        "scorable": is_scorable(),
        "status": "tracked-only",
        "contracts": plans,
    }

    if not base_url or not is_scorable():
        (run_dir / "run.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(
            "WebArena Stage 0: evidence layout scaffolded at "
            f"{run_dir} for {len(contracts)} contracts. Tracked-only - set "
            "WEBARENA_BASE_URL and pin environment.revision to execute live."
        )
        return 0

    # Live smoke path: write run.json AFTER _execute_live() with the real outcome (never pre-claim success).
    status, exit_code, detail = _execute_live(contracts, run_dir, base_url)
    summary["status"] = status
    if detail:
        summary["detail"] = detail
    (run_dir / "run.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return exit_code


def _execute_live(contracts: list[TaskContract], run_dir: Path, base_url: str) -> tuple[str, int, str | None]:
    # In-process dev smoke harness: declare loopback bind scope, tokenless loopback, and tracing before import.
    os.environ.setdefault("API_BIND_SCOPE", "loopback")
    os.environ.setdefault("API_ALLOW_TOKENLESS_LOOPBACK", "true")
    os.environ.setdefault("ENABLE_TRACING", "true")
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "controller"))
        from app.main import app
        from fastapi.testclient import TestClient
    except Exception as exc:  # noqa: BLE001 - missing controller is a skip
        detail = f"controller not importable ({type(exc).__name__}: {exc})"
        print(f"[webarena] SKIP live smoke: {detail}.")
        return "skipped", 77, detail

    try:
        with TestClient(app, base_url="http://127.0.0.1") as client:
            for contract in contracts:
                plan = contract.evidence_plan(run_dir)
                created = client.post("/sessions", json={"name": f"webarena-{contract.id}"})
                created.raise_for_status()
                session_id = created.json().get("id") or created.json().get("session_id")
                closed = False
                try:
                    client.post(
                        f"/sessions/{session_id}/actions/navigate",
                        json={"url": base_url},
                    ).raise_for_status()
                    observe_resp = client.get(f"/sessions/{session_id}/observe")
                    observe_resp.raise_for_status()
                    observed = observe_resp.json()
                    plan["actions"].write_text(
                        json.dumps([{"action": "navigate", "url": base_url}], indent=2),
                        encoding="utf-8",
                    )
                    plan["model_decisions"].write_text(
                        json.dumps({"mode": "stage0-smoke", "goal": contract.goal, "observation": observed}, indent=2),
                        encoding="utf-8",
                    )
                    shot_resp = client.post(f"/sessions/{session_id}/screenshot")
                    shot_resp.raise_for_status()
                    shot_url = shot_resp.json().get("screenshot_url")
                    if not isinstance(shot_url, str) or not shot_url.startswith("/"):
                        raise RuntimeError(f"missing screenshot_url for contract {contract.id}")
                    img = client.get(shot_url)
                    img.raise_for_status()
                    (plan["screenshots"] / "step-01.png").write_bytes(img.content)
                    # Close the session first so Playwright flushes trace.zip, then fetch GET /sessions/{id}/trace.
                    close_resp = client.delete(f"/sessions/{session_id}")
                    close_resp.raise_for_status()
                    closed = True
                    trace_resp = client.get(f"/sessions/{session_id}/trace")
                    trace_resp.raise_for_status()
                    trace_url = trace_resp.json().get("trace_url")
                    if not isinstance(trace_url, str) or not trace_url.startswith("/"):
                        raise RuntimeError(f"missing trace_url for contract {contract.id}")
                    trace_file = client.get(trace_url)
                    trace_file.raise_for_status()
                    plan["trace"].write_bytes(trace_file.content)
                finally:
                    if not closed:
                        client.delete(f"/sessions/{session_id}")
    except Exception as exc:  # noqa: BLE001 - report real failure status & non-zero exit
        detail = f"{type(exc).__name__}: {exc}"
        print(f"[webarena] FAIL live smoke: {detail}.")
        return "failed", 1, detail

    print(f"[webarena] Live smoke evidence written under {run_dir}.")
    return "smoke-executed", 0, None


def main() -> int:
    parser = argparse.ArgumentParser(description="WebArena Stage 0 contract runner.")
    parser.add_argument("--execute", action="store_true", help="materialize evidence layout / drive live env")
    args = parser.parse_args()
    return _cmd_execute() if args.execute else _cmd_validate()


if __name__ == "__main__":
    raise SystemExit(main())
