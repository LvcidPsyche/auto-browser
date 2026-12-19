"""Retired settings validation (STEALTH_ENABLED, STEALTH_PROFILE, USER_AGENT_POOL)."""

from __future__ import annotations

import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from app.config import Settings

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "docker-compose.yml"


class RetiredSettingsTests(unittest.TestCase):
    def test_unset_and_empty_values_start_without_warning(self) -> None:
        retired_keys = ("STEALTH_ENABLED", "STEALTH_PROFILE", "USER_AGENT_POOL")
        for env in (
            {},
            {"STEALTH_ENABLED": "", "STEALTH_PROFILE": "", "USER_AGENT_POOL": ""},
            {"STEALTH_ENABLED": "   ", "STEALTH_PROFILE": "\t", "USER_AGENT_POOL": "\n"},
        ):
            with self.subTest(env=env):
                with patch.dict(os.environ, {}, clear=False):
                    for key in retired_keys:
                        os.environ.pop(key, None)
                    os.environ.update(env)
                    with self.assertNoLogs("app.config", level="WARNING"):
                        settings = Settings(_env_file=None)
                self.assertIsNone(settings.stealth_enabled)
                self.assertIsNone(settings.stealth_profile)
                self.assertIsNone(settings.user_agent_pool)

    def test_stealth_enabled_true_spellings_refuse_startup(self) -> None:
        true_spellings = (
            "1",
            "on",
            "ON",
            "On",
            "t",
            "T",
            "true",
            "TRUE",
            "True",
            "y",
            "Y",
            "yes",
            "YES",
            "Yes",
            " true ",
            "\t1\n",
        )
        for raw in true_spellings:
            with self.subTest(value=raw):
                with patch.dict(os.environ, {"STEALTH_ENABLED": raw}, clear=False):
                    with self.assertRaises(ValidationError) as raised:
                        Settings(_env_file=None)
                self.assertIn("STEALTH_ENABLED", str(raised.exception))

    def test_stealth_enabled_non_true_and_malformed_values_warn_and_ignore(self) -> None:
        for raw in ("false", "FALSE", "0", "off", "f", "n", "no", "enabled", "2", "maybe"):
            with self.subTest(value=raw):
                with patch.dict(os.environ, {"STEALTH_ENABLED": raw}, clear=False):
                    with self.assertLogs("app.config", level=logging.WARNING) as logs:
                        settings = Settings(_env_file=None)
                self.assertIsNone(settings.stealth_enabled)
                self.assertTrue(any("STEALTH_ENABLED" in line for line in logs.output), logs.output)

    def test_stealth_profile_and_user_agent_pool_warn_and_ignore(self) -> None:
        for key, values in (
            ("STEALTH_PROFILE", ("off", "light", "aggressive", "stealthy")),
            ("USER_AGENT_POOL", ("Custom/1.0", "Mozilla/5.0 (A)|Mozilla/5.0 (B)")),
        ):
            for raw in values:
                with self.subTest(key=key, value=raw):
                    with patch.dict(os.environ, {key: raw}, clear=False):
                        with self.assertLogs("app.config", level=logging.WARNING) as logs:
                            settings = Settings(_env_file=None)
                    self.assertIsNone(getattr(settings, key.lower()))
                    self.assertTrue(any(key in line for line in logs.output), logs.output)
        self.assertFalse(hasattr(Settings(_env_file=None), "random_user_agent"))

    def test_env_file_and_shell_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"

            env_file.write_text("STEALTH_ENABLED=true\n", encoding="utf-8")
            with self.assertRaises(ValidationError) as raised:
                Settings(_env_file=env_file)
            self.assertIn("STEALTH_ENABLED", str(raised.exception))

            # Shell environment overrides .env: false warns and starts.
            with patch.dict(os.environ, {"STEALTH_ENABLED": "false"}, clear=False):
                with self.assertLogs("app.config", level=logging.WARNING) as logs:
                    settings = Settings(_env_file=env_file)
            self.assertIsNone(settings.stealth_enabled)
            self.assertTrue(any("STEALTH_ENABLED" in line for line in logs.output), logs.output)

            # Shell true overrides .env false: refuses startup.
            env_file.write_text("STEALTH_ENABLED=false\n", encoding="utf-8")
            with patch.dict(os.environ, {"STEALTH_ENABLED": "yes"}, clear=False):
                with self.assertRaises(ValidationError):
                    Settings(_env_file=env_file)


@unittest.skipUnless(COMPOSE.is_file(), "docker-compose.yml is not shipped inside the controller image")
class ComposeRetiredSettingsPassThroughTests(unittest.TestCase):
    def test_controller_passes_through_empty_default_for_retired_settings(self) -> None:
        from tests.test_container_hardening import _service_block

        controller = _service_block(COMPOSE.read_text(encoding="utf-8"), "controller")
        self.assertRegex(controller, r"(?m)^      STEALTH_ENABLED: \$\{STEALTH_ENABLED:-\}$")
        self.assertRegex(controller, r"(?m)^      STEALTH_PROFILE: \$\{STEALTH_PROFILE:-\}$")


if __name__ == "__main__":
    unittest.main()
