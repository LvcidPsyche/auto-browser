"""Red-first regression tests for GET /share/{token}/observe URL stripping (7c-3)."""

from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes.share import create_share_router


class ShareObserveUrlScrubTests(unittest.TestCase):
    def _client(self, observed_url: str) -> TestClient:
        app = FastAPI()
        manager = SimpleNamespace(
            share_snapshot=AsyncMock(
                return_value={
                    "url": observed_url,
                    "title": "Demo",
                    "screenshot_path": str(Path("frame.png")),
                }
            ),
            pii_scrubber=None,
            audit=SimpleNamespace(append=AsyncMock()),
        )
        share_manager = SimpleNamespace(
            token_info=MagicMock(return_value={"valid": True, "session_id": "session-1"}),
            record_view=AsyncMock(),
        )
        settings = SimpleNamespace(artifact_root=".")
        app.include_router(create_share_router(manager=manager, share_manager=share_manager, settings=settings))
        return TestClient(app, base_url="http://127.0.0.1")

    def test_share_observe_strips_query_percent_encoded_params_and_fragment(self) -> None:
        raw = "https://app.example.com/callback?co%64e=oauth-code-1&token=secret-q-999#access_token=secret-frag-888"
        client = self._client(raw)

        resp = client.get("/share/demo-token/observe")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["url"], "https://app.example.com/callback")

    def test_share_observe_strips_authority_userinfo(self) -> None:
        raw = "https://alice:top-secret-pw@app.example.com:8443/cb?x=1#y=2"
        client = self._client(raw)

        resp = client.get("/share/demo-token/observe")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["url"], "https://app.example.com:8443/cb")

    def test_share_observe_keeps_clean_origin_and_path_and_fails_closed_on_malformed(self) -> None:
        client = self._client("https://app.example.com/dashboard/items")
        self.assertEqual(
            client.get("/share/demo-token/observe").json()["url"], "https://app.example.com/dashboard/items"
        )

        bad_client = self._client("https://alice:pw@app.example.com:badport/cb")
        self.assertEqual(bad_client.get("/share/demo-token/observe").json()["url"], "")
