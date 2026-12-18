"""Record ids must name a record inside the store, never a path out of it.

The file-backed stores built paths as ``root / f"{id}.json"``. REST path
parameters cannot carry "/", but MCP tool arguments can, so an id such as
"../outside" read a file next to the store root. Each test plants a record that
would parse successfully just outside the root, so a regression returns it
instead of failing for an unrelated reason.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from string import ascii_lowercase, digits

from app.agent_jobs import AgentJobStore
from app.approval_backends import FileApprovalStore
from app.models import ApprovalRecord, BrowserActionDecision, SessionRecord
from app.session_store import FileSessionStore
from app.utils import record_path
from app.witness import WitnessRecorder

RECEIPT = {
    "profile": "normal",
    "event_type": "browser_action",
    "status": "ok",
    "action": "click",
    "action_class": "write",
    "operator": {"id": "alice", "source": "header"},
}
ESCAPES = ("../planted", "nested/../../planted", "/tmp/planted", "..", ".hidden", "")


def _approval(record_id: str) -> ApprovalRecord:
    return ApprovalRecord(
        id=record_id,
        session_id="planted",
        kind="payment",
        status="pending",
        created_at="2026-01-01T00:00:00Z",
        updated_at="2026-01-01T00:00:00Z",
        reason="planted",
        action=BrowserActionDecision(action="click", reason="planted", selector="#pay"),
    )


def _session_record(record_id: str) -> SessionRecord:
    return SessionRecord(
        id=record_id,
        name="planted",
        created_at="2026-01-01T00:00:00Z",
        updated_at="2026-01-01T00:00:00Z",
        status="closed",
        current_url="https://example.com",
        title="planted",
        artifact_dir="/tmp",
        takeover_url="http://127.0.0.1:6080",
        remote_access={},
    )


def _plant_other_spelling(stored: Path, name: str) -> None:
    """Where the disk does not reach ``stored`` by the file name ``name``, a copy of it is put there under that name."""
    other = stored.with_name(name)
    if not other.exists():
        other.write_bytes(stored.read_bytes())


class RecordPathTests(unittest.TestCase):
    def test_plain_ids_resolve_inside_the_root(self) -> None:
        root = Path("/data/store")
        self.assertEqual(record_path(root, "a1b2c3d4e5f6", ".json"), root / "a1b2c3d4e5f6.json")
        self.assertEqual(record_path(root, "auth-profiles", ".jsonl"), root / "auth-profiles.jsonl")

    def test_ids_that_are_not_one_plain_name_do_not_exist(self) -> None:
        for record_id in ESCAPES:
            with self.subTest(record_id=record_id), self.assertRaises(KeyError):
                record_path(Path("/data/store"), record_id, ".json")

    def test_an_id_is_a_lowercase_letter_or_digit_then_those_dot_underscore_or_dash(self) -> None:
        root = Path("/data/store")
        characters = [chr(code) for code in range(128)]
        for prefix, allowed in (("", ascii_lowercase + digits), ("a", ascii_lowercase + digits + "._-")):
            for character in characters:
                record_id = prefix + character
                with self.subTest(record_id=record_id):
                    if character in allowed:
                        self.assertEqual(record_path(root, record_id, ".json"), root / f"{record_id}.json")
                    else:
                        with self.assertRaises(KeyError):
                            record_path(root, record_id, ".json")

    def test_other_spellings_of_an_id_and_longer_ids_do_not_exist(self) -> None:
        root = Path("/data/store")
        longest = "a" * 128
        self.assertEqual(record_path(root, longest, ".json"), root / f"{longest}.json")
        for record_id in ("A1B2C3D4E5F6", "a1B2c3D4e5F6", "AUTH-PROFILES", "auth-Profiles", longest + "a", "caf\u00e9"):
            with self.subTest(record_id=record_id):
                with self.assertRaises(KeyError) as missing:
                    record_path(root, record_id, ".json")
                self.assertIs(type(missing.exception), KeyError)


class StoreIdSpellingTests(unittest.IsolatedAsyncioTestCase):
    record_id = "abcdef012345"

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    async def _assert_other_spellings_are_unknown(self, read, suffix: str) -> None:
        """Other spellings of the id raise KeyError; where the disk does not reach the stored file by one, a copy of
        that file is put there under it."""
        stored = self.root / (self.record_id + suffix)
        for name in (self.record_id.upper(), self.record_id.capitalize()):
            with self.subTest(record_id=name):
                _plant_other_spelling(stored, name + suffix)
                with self.assertRaises(KeyError) as missing:
                    await read(name)
                self.assertIs(type(missing.exception), KeyError)

    async def test_an_agent_job_answers_only_to_the_id_it_was_written_under(self) -> None:
        store = AgentJobStore(self.root)
        job = await store.create(session_id="session-1", kind="agent_run", request={}, job_id=self.record_id)
        await self._assert_other_spellings_are_unknown(store.get, ".json")
        self.assertEqual(await store.get(self.record_id), job)

    async def test_a_session_record_answers_only_to_the_id_it_was_written_under(self) -> None:
        store = FileSessionStore(self.root)
        session = _session_record(self.record_id)
        await store.upsert(session)
        await self._assert_other_spellings_are_unknown(store.get, ".json")
        self.assertEqual(await store.get(self.record_id), session)

    async def test_a_witness_chain_answers_only_to_the_scope_it_was_written_under(self) -> None:
        store = WitnessRecorder(self.root)
        receipt = await store.record(self.record_id, **RECEIPT)
        await self._assert_other_spellings_are_unknown(store.list, ".jsonl")
        self.assertEqual(await store.list(self.record_id), [receipt])


class StoreContainmentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / "store"
        self.root.mkdir()

    async def test_session_store(self) -> None:
        (self.base / "planted.json").write_text(_session_record("planted").model_dump_json(), encoding="utf-8")
        store = FileSessionStore(self.root)

        with self.assertRaises(KeyError):
            await store.get("../planted")

    async def test_agent_job_store(self) -> None:
        (self.base / "planted.json").write_text("{}", encoding="utf-8")
        store = AgentJobStore(self.root)

        with self.assertRaises(KeyError):
            await store.get("../planted")

    async def test_approval_store(self) -> None:
        (self.base / "planted.json").write_text(_approval("planted").model_dump_json(), encoding="utf-8")
        # It reads where it lies: from the root below it, only containment refuses it, not a record that will not parse.
        self.assertEqual((await FileApprovalStore(self.base).get("planted")).id, "planted")
        store = FileApprovalStore(self.root)

        with self.assertRaises(KeyError):
            await store.get("../planted")

    async def test_witness_scope(self) -> None:
        planted_witness = WitnessRecorder(self.base)
        await planted_witness.record("planted", **RECEIPT)
        store = WitnessRecorder(self.root)

        with self.assertRaises(KeyError):
            await store.list("../planted")

        # A plain scope still reads normally.
        await store.record("session-1", **RECEIPT)
        self.assertEqual(len(await store.list("session-1")), 1)


if __name__ == "__main__":
    unittest.main()
