"""A folder under UPLOAD_ROOT or AUTH_ROOT is known by the name the root lists it under; another name a disk gives it
answers as a missing file. AUTO_BROWSER_TEST_FOLDING_DIR puts these tests' folders on a disk that ignores case.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.browser.services import auth_profiles, uploads
from app.models import OperatorIdentity
from app.session_ownership import acting_as
from tests.test_upload_session_isolation import SELECTOR, build_manager

ALICE = OperatorIdentity(id="alice", source="token")
BOB = OperatorIdentity(id="bob", source="token")


def other_names(folder: Path) -> list[str]:
    """Names other than its own that reach ``folder`` on this disk: the other case, and an 8.3 short name."""
    found = []
    for name in (folder.name.swapcase(), folder.name[:6].upper() + "~1"):
        other = folder.parent / name
        if name != folder.name and other.exists() and os.path.samefile(other, folder):
            found.append(name)
    return found


def listing_without(*names: str):
    """os.listdir, which both checks list their root with, answering without ``names``."""
    listdir = os.listdir
    return patch("os.listdir", side_effect=lambda folder: [name for name in listdir(folder) if name not in names])


class FolderListedNameTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        folder = tempfile.TemporaryDirectory(dir=os.environ.get("AUTO_BROWSER_TEST_FOLDING_DIR") or None)
        self.addCleanup(folder.cleanup)
        self.manager = build_manager(Path(folder.name))
        self.manager.settings.api_bearer_tokens = "alice:token-a,bob:token-b"
        self.uploads = Path(self.manager.settings.upload_root)
        self.auth = Path(self.manager.settings.auth_root)
        with acting_as(ALICE):
            self.alice = (await self.manager.create_session(name="a"))["id"]
        with acting_as(BOB):
            self.bob = (await self.manager.create_session(name="b"))["id"]
        (self.uploads / self.alice / "secret.pdf").write_text("PRIVATE", encoding="utf-8")
        (self.uploads / "invoices").mkdir()
        (self.uploads / "invoices" / "march.txt").write_text("shared", encoding="utf-8")
        # A state file in a session's folder with no owner marker: its owner is the session record's.
        (self.auth / self.alice / "state.json").write_text("{}", encoding="utf-8")
        profile = self.auth / "profiles" / "alice-login"
        profile.mkdir(parents=True)
        (profile / "profile.json").write_text(json.dumps({"owner": "alice"}), encoding="utf-8")
        (profile / "state.json").write_text("{}", encoding="utf-8")
        with acting_as(ALICE):
            await self.manager.close_session(self.alice)

    async def _load_state(self, path: str) -> Path:
        source = self.manager.auth_profiles.storage_state_source(path)
        await self.manager.auth_profiles.require_session_record_access(source)
        return source

    async def test_another_name_of_an_owned_folder_is_refused(self) -> None:
        staged = [f"{name}/secret.pdf" for name in other_names(self.uploads / self.alice)]
        states = [f"{name}/state.json" for name in other_names(self.auth / self.alice)]
        states += [f"{name}/alice-login/state.json" for name in other_names(self.auth / "profiles")]
        if not staged + states:
            self.skipTest("this disk reaches these folders by their own names only")
        with acting_as(BOB):
            for path in staged:
                with self.subTest(upload=path), self.assertRaises((PermissionError, FileNotFoundError)):
                    await self.manager.upload(self.bob, file_path=path, approved=False, selector=SELECTOR)
            for path in states:
                with self.subTest(storage_state_path=path), self.assertRaises((PermissionError, FileNotFoundError)):
                    await self._load_state(path)

    async def test_the_listed_names_keep_their_answers(self) -> None:
        with acting_as(BOB):
            with self.assertRaises(PermissionError):
                await self.manager.upload(
                    self.bob, file_path=f"{self.alice}/secret.pdf", approved=False, selector=SELECTOR
                )
            with self.assertRaises(PermissionError):
                await self._load_state(f"{self.alice}/state.json")
            with self.assertRaises(FileNotFoundError):
                await self._load_state("profiles/alice-login/state.json")
        with acting_as(ALICE):
            await self._load_state(f"{self.alice}/state.json")
            await self._load_state("profiles/alice-login/state.json")

    async def test_an_upload_folder_the_root_does_not_list_answers_as_a_missing_file(self) -> None:
        path = "invoices/march.txt"
        with acting_as(BOB):
            session = await self.manager.get_session(self.bob)
            safe_path = self.manager.uploads.safe_path
            self.assertEqual(await safe_path(path, session=session), (self.uploads / path).resolve())
            with listing_without("invoices"), self.assertRaises(FileNotFoundError) as missing:
                await safe_path(path, session=session)
            self.assertIs(type(missing.exception), FileNotFoundError)
            self.assertEqual(str(missing.exception), uploads._missing_upload(path))
            with listing_without(self.alice), self.assertRaises(PermissionError):
                await safe_path(f"{self.alice}/secret.pdf", session=session)

    async def test_an_upload_root_that_does_not_exist_answers_as_a_missing_file(self) -> None:
        path = "invoices/march.txt"
        self.manager.settings.upload_root = str(self.uploads / "gone")
        with acting_as(BOB):
            session = await self.manager.get_session(self.bob)
            with self.assertRaises(FileNotFoundError) as missing:
                await self.manager.uploads.safe_path(path, session=session)
        self.assertEqual(str(missing.exception), uploads._missing_upload(path))

    async def test_an_auth_folder_the_root_does_not_list_answers_as_a_missing_file(self) -> None:
        for path in (f"{self.alice}/state.json", "profiles/alice-login/state.json"):
            with self.subTest(storage_state_path=path), acting_as(ALICE):
                self.assertEqual(await self._load_state(path), (self.auth / path).resolve())
                with listing_without(path.split("/")[0]), self.assertRaises(FileNotFoundError) as missing:
                    await self._load_state(path)
                self.assertIs(type(missing.exception), FileNotFoundError)
                self.assertEqual(str(missing.exception), str(auth_profiles._no_file_in_auth_root(path)))


if __name__ == "__main__":
    unittest.main()
