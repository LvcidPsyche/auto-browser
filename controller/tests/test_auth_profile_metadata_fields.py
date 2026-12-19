"""Auth profile saves omit site-specific platform fields while preserving existing metadata on read."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.browser.services.auth_profiles import BrowserAuthProfileService
from app.browser_manager import BrowserManager
from tests.test_browser_manager_create_session import _settings


class AuthProfileMetadataFieldsTests(unittest.IsolatedAsyncioTestCase):
    async def test_save_omits_platform_and_read_keeps_existing_keys(self) -> None:
        self.assertFalse(hasattr(BrowserAuthProfileService, "current_platform"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manager = BrowserManager(_settings(root))
            page = SimpleNamespace(url="https://example.com/account", title=AsyncMock(return_value="Account"))
            session = SimpleNamespace(
                id="s1",
                page=page,
                context=object(),
                owner=None,
                last_auth_state_path=None,
                auth_profile_name=None,
                auth_dir=root / "auth" / "s1",
            )
            session.auth_dir.mkdir(parents=True, exist_ok=True)
            manager.diagnostics._shown_url = lambda _p: "https://example.com/account"  # type: ignore[method-assign]
            manager.diagnostics._shown_title = AsyncMock(return_value="Account")  # type: ignore[method-assign]

            async def write_empty_state(_context, destination: Path) -> dict[str, object]:
                destination.write_text("{}", encoding="utf-8")
                return {"path": str(destination), "encrypted": False}

            manager.auth_state.write_storage_state = AsyncMock(side_effect=write_empty_state)  # type: ignore[method-assign]

            saved = await manager.auth_profiles.save_for_session(session, "acct")
            self.assertNotIn("platform", saved["metadata"])

            # Previously saved profile files that still carry "platform" keep it when read.
            meta_path = manager.auth_profiles.metadata_path("acct", create=False)
            existing = json.loads(meta_path.read_text(encoding="utf-8"))
            existing["platform"] = "example-site"
            meta_path.write_text(json.dumps(existing), encoding="utf-8")
            self.assertEqual(manager.auth_profiles.read_metadata("acct").get("platform"), "example-site")


if __name__ == "__main__":
    unittest.main()
