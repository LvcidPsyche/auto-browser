"""Unit tests for scripts/check_shipped_presentation.py."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "check_shipped_presentation.py"


def _load_checker():
    spec = importlib.util.spec_from_file_location("check_shipped_presentation", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(SCRIPT.is_file(), "scripts/ is not shipped inside the controller image")
class CheckShippedPresentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.checker = _load_checker()

    def test_every_forbidden_pattern_is_caught(self) -> None:
        samples = [
            ("add_init_script", "await context.add_init_script(src)\n"),
            ("addInitScript", "await page.addInitScript(() => {});\n"),
            ("addScriptToEvaluateOnNewDocument", 'cdp.send("Page.addScriptToEvaluateOnNewDocument", {})\n'),
            (
                "defineProperty(navigator|screen|prototype)",
                "Object.defineProperty(navigator, 'webdriver', { get: () => false });\n",
            ),
            (
                "defineProperty(navigator|screen|prototype)",
                "Object.defineProperty(\n  navigator,\n  'webdriver',\n  { get: () => false }\n);\n",
            ),
            (
                "defineProperty(navigator|screen|prototype)",
                "Object.defineProperty(screen, 'colorDepth', { get: () => 24 });\n",
            ),
            (
                "defineProperty(navigator|screen|prototype)",
                "Object.defineProperty(HTMLCanvasElement.prototype, 'toDataURL', { value: fn });\n",
            ),
            ("Function.prototype.toString=", "Function.prototype.toString = patched;\n"),
            ("Interface.prototype.member=", "HTMLCanvasElement.prototype.toDataURL = patched;\n"),
            ("Interface.prototype.member=", "HTMLCanvasElement.prototype['toDataURL'] = patched;\n"),
            ("--disable-blink-features", '"--disable-blink-features=AutomationControlled",\n'),
        ]
        for expected_rule, line in samples:
            with self.subTest(rule=expected_rule, line=line.strip()):
                findings = self.checker.scan_text("sample.js", line)
                rules = {item.rule for item in findings}
                self.assertIn(expected_rule, rules, findings)

    def test_clean_code_and_equality_checks_pass(self) -> None:
        clean = "\n".join(
            [
                "const same = Object.getPrototypeOf(ctx) === CanvasRenderingContext2D.prototype;",
                "const cmp = HTMLCanvasElement.prototype.toDataURL === orig;",
                'const args = ["--no-first-run", "--lang=en-US,en"];',
                "def helper(value: str) -> str:",
                "    return value.strip()",
            ]
        )
        self.assertEqual(self.checker.scan_text("clean.py", clean), [])

    def test_directory_and_wheel_scanning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clean_dir = root / "clean"
            clean_dir.mkdir()
            (clean_dir / "ok.py").write_text("x = 1\n", encoding="utf-8")
            self.assertEqual(self.checker.main([str(clean_dir)]), 0)

            dirty_file = clean_dir / "bad.mjs"
            dirty_file.write_text('const flag = "--disable-blink-features=AutomationControlled";\n', encoding="utf-8")
            self.assertEqual(self.checker.main([str(clean_dir)]), 1)

            clean_whl = root / "clean-1.0.0-py3-none-any.whl"
            with zipfile.ZipFile(clean_whl, "w") as archive:
                archive.writestr("pkg/__init__.py", "VALUE = 1\n")
            self.assertEqual(self.checker.main([str(clean_whl)]), 0)

            dirty_whl = root / "dirty-1.0.0-py3-none-any.whl"
            with zipfile.ZipFile(dirty_whl, "w") as archive:
                archive.writestr("pkg/hook.py", "await context.add_init_script('1')\n")
            self.assertEqual(self.checker.main([str(dirty_whl)]), 1)

    def test_missing_or_empty_target_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty_dir = root / "empty"
            empty_dir.mkdir()
            self.assertEqual(self.checker.main([str(empty_dir)]), 1)
            self.assertEqual(self.checker.main([str(root / "does-not-exist")]), 1)

    def test_shipped_first_party_files_are_clean(self) -> None:
        targets = [
            REPO / "controller" / "app",
            REPO / "controller" / "entrypoint.sh",
            REPO / "browser-node" / "entrypoint.sh",
            REPO / "browser-node" / "server.mjs",
            REPO / "browser-node" / "sandbox.mjs",
            REPO / "browser-node" / "sandbox-report.mjs",
            REPO / "browser-node" / "novnc_origin.py",
            REPO / "browser-node" / "policies",
            REPO / "client" / "auto_browser_client",
            REPO / "integrations" / "langchain" / "auto_browser_langchain",
            REPO / "packaging" / "auto-browser-mcp",
        ]
        self.assertEqual(self.checker.main([str(path) for path in targets]), 0)


if __name__ == "__main__":
    unittest.main()
