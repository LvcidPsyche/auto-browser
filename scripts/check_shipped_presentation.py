#!/usr/bin/env python3
"""Check shipped first-party files and wheels for browser presentation overrides.

    python scripts/check_shipped_presentation.py <path> [<path> ...]

Each target may be a file, a directory (walked recursively, skipping
``__pycache__`` and ``node_modules``), or a ``.whl`` archive (every non-binary
member scanned). Exits non-zero if any forbidden pattern appears, if a target
does not exist, or if no files are scanned.

Any allowlist entry in ``ALLOWLIST`` requires a documented reason; none is
expected.
"""

from __future__ import annotations

import argparse
import re
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

# Any entry here requires an explicit reason; none is expected.
# Keyed by (normalized_relative_path, rule_name) -> reason.
ALLOWLIST: dict[tuple[str, str], str] = {}

RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("add_init_script", re.compile(r"\badd_init_script\b")),
    ("addInitScript", re.compile(r"\baddInitScript\b")),
    ("addScriptToEvaluateOnNewDocument", re.compile(r"\baddScriptToEvaluateOnNewDocument\b")),
    (
        "defineProperty(navigator|screen|prototype)",
        re.compile(r"\bdefineProperty\s*\(\s*(?:window\.)?(?:navigator|screen|[A-Z][A-Za-z0-9_]*\.prototype)\b"),
    ),
    (
        "Function.prototype.toString=",
        re.compile(r"\bFunction\.prototype(?:\.toString|\s*\[\s*['\"]toString['\"]\s*\])\s*=(?!=)"),
    ),
    (
        "Interface.prototype.member=",
        re.compile(r"\b[A-Z][A-Za-z0-9_]*\.prototype(?:\.[A-Za-z_$][A-Za-z0-9_$]*|\s*\[[^\]]+\])\s*=(?!=)"),
    ),
    ("--disable-blink-features", re.compile(r"--disable-blink-features\b")),
)

SKIP_DIRS = frozenset({"__pycache__", "node_modules", ".git"})
SKIP_SUFFIXES = frozenset({".pyc", ".pyo", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff", ".woff2"})


@dataclass(frozen=True)
class Finding:
    source: str
    line: int
    rule: str
    snippet: str


def _is_binary(data: bytes) -> bool:
    return b"\x00" in data


def scan_text(source: str, text: str) -> list[Finding]:
    findings: list[Finding] = []
    norm_source = source.replace("\\", "/")
    lines = text.splitlines()
    for rule_name, pattern in RULES:
        for match in pattern.finditer(text):
            if (norm_source, rule_name) in ALLOWLIST:
                continue
            lineno = text.count("\n", 0, match.start()) + 1
            snippet = lines[lineno - 1].strip()[:160] if 1 <= lineno <= len(lines) else match.group(0)[:160]
            findings.append(
                Finding(
                    source=norm_source,
                    line=lineno,
                    rule=rule_name,
                    snippet=snippet,
                )
            )
    findings.sort(key=lambda item: (item.line, item.rule))
    return findings


def scan_wheel(wheel_path: Path) -> tuple[int, list[Finding]]:
    scanned = 0
    findings: list[Finding] = []
    with zipfile.ZipFile(wheel_path) as archive:
        for info in sorted(archive.infolist(), key=lambda item: item.filename):
            if info.is_dir():
                continue
            member_path = Path(info.filename)
            if any(part in SKIP_DIRS for part in member_path.parts):
                continue
            if member_path.suffix.lower() in SKIP_SUFFIXES:
                continue
            raw = archive.read(info.filename)
            if _is_binary(raw):
                continue
            scanned += 1
            text = raw.decode("utf-8", errors="replace")
            findings.extend(scan_text(f"{wheel_path.name}:{info.filename}", text))
    return scanned, findings


def scan_file(file_path: Path, display: str | None = None) -> tuple[int, list[Finding]]:
    if file_path.suffix.lower() == ".whl":
        return scan_wheel(file_path)
    if file_path.suffix.lower() in SKIP_SUFFIXES:
        return 0, []
    raw = file_path.read_bytes()
    if _is_binary(raw):
        return 0, []
    text = raw.decode("utf-8", errors="replace")
    return 1, scan_text(display or file_path.as_posix(), text)


def scan_target(target: Path) -> tuple[int, list[Finding]]:
    if not target.exists():
        raise FileNotFoundError(f"target does not exist: {target}")
    if target.is_file():
        return scan_file(target)
    scanned = 0
    findings: list[Finding] = []
    for path in sorted(target.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(target).parts):
            continue
        file_count, file_findings = scan_file(path, display=path.as_posix())
        scanned += file_count
        findings.extend(file_findings)
    return scanned, findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("targets", nargs="+", type=Path, help="file, directory, or .whl archive to check")
    args = parser.parse_args(argv)

    total_scanned = 0
    all_findings: list[Finding] = []
    for target in args.targets:
        try:
            count, findings = scan_target(target)
        except (FileNotFoundError, OSError, zipfile.BadZipFile) as exc:
            print(f"FAIL: {exc}", file=sys.stderr)
            return 1
        total_scanned += count
        all_findings.extend(findings)

    if total_scanned == 0:
        print("FAIL: no files were scanned", file=sys.stderr)
        return 1

    if all_findings:
        for item in all_findings:
            print(f"FAIL {item.source}:{item.line} [{item.rule}]: {item.snippet}", file=sys.stderr)
        print(
            f"FAIL: {len(all_findings)} presentation-override match(es) across {total_scanned} scanned file(s)",
            file=sys.stderr,
        )
        return 1

    print(f"OK: 0 presentation-override matches across {total_scanned} scanned file(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
