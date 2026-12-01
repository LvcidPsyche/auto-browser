from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, SerializerFunctionWrapHandler, model_serializer

from ..config import get_settings
from ..network_inspector import URL_SCRUB_MAX_BYTES, scrub_url
from ..pii_scrub import PiiScrubber
from ..pii_secret_fields import record_withholds
from ..sqlite_utils import connect_sqlite
from ..utils import without_lone_surrogates

_REDACTED = "[REDACTED]"
# Deterministic structural limits on trace record traversal: ordinary multi-step runs stay far below these, while
# adversarial deeply-nested or tens-of-thousands-of-keys payloads fail closed (`_REDACTED`, `read_cut=True`).
MAX_TRACE_ITEMS = 50_000
MAX_TRACE_DEPTH = 64


class _TraceReadBounds:
    __slots__ = ("items", "cut")

    def __init__(self) -> None:
        self.items = 0
        self.cut = False

    def take(self) -> bool:
        if self.cut:
            return False
        self.items += 1
        if self.items > MAX_TRACE_ITEMS:
            self.cut = True
            return False
        return True


# The keys that hold what an action typed or chose (`value` and `label`, for select_option) and who it signed in as.
# They are redacted when the action is marked sensitive.
# Beside a sensitive flag, `text` and `text_preview` are hidden in any dict; `value`, `label` and `username` only in an
# action's own payload, because a site's own row can carry a "sensitive" key and those are its data. That rule stops
# at the page data an event carries (_PAGE_DATA_KEYS): a row there keeps what final_observation keeps.
_TYPED_TEXT_KEYS = frozenset({"text", "text_preview"})
_ACTION_TYPED_TEXT_KEYS = _TYPED_TEXT_KEYS | {"value", "label", "username"}
_PAGE_DATA_KEYS = frozenset({"observation", "before", "after"})
_SENSITIVE_FLAG_KEYS = ("sensitive", "text_redacted")
# The keys of an agent step's observation that point at its screenshot.
_SCREENSHOT_KEYS = ("screenshot_path", "screenshot_url")
# A URL in text ends at whitespace, a double quote or an angle bracket, and a trailing run of `,;)]}` is punctuation
# after it. An apostrophe is legal inside a URL (`?q=o'neil&token=...`), so it ends one only when it closes a quoted
# string: when whitespace, `,;:)]}`, the end, or sentence punctuation (`.!?`) and then whitespace or the end follows it.
# An apostrophe before a letter or a digit stays ambiguous and stays in the URL.
_URL_PATTERN = re.compile(
    r"""https?://(?:[^\s"'<>]|'(?![\s,;:)\]}]|[.!?](?:\s|\Z)|\Z))*[^\s"'<>,;)\]}]""",
    re.IGNORECASE,
)


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def hash_payload(payload: Any) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


class TraceEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    step_idx: int = 0
    event_type: str = Field(min_length=1, max_length=120)
    timestamp: float = Field(default_factory=time.time)
    payload: dict[str, Any] = Field(default_factory=dict)
    previous_hash: str = ""
    entry_hash: str = ""

    def with_hash(self) -> "TraceEvent":
        data = self.model_dump(exclude={"entry_hash"})
        self.entry_hash = hash_payload(data)
        return self


class TraceIntegrityError(ValueError):
    pass


class TraceEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    contract_hash: str
    events: list[TraceEvent] = Field(default_factory=list)
    final_observation: dict[str, Any] = Field(default_factory=dict)
    network_entries: list[dict[str, Any]] = Field(default_factory=list)
    extracted_data: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)
    read_cut: bool = False

    @model_serializer(mode="wrap")
    def _without_an_uncut_read(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        dumped = handler(self)
        if not self.read_cut:
            dumped.pop("read_cut", None)
        return dumped

    def evidence_kinds(self) -> set[str]:
        kinds = {"trace"}
        event_types = {event.event_type for event in self.events}
        if any(event_type.startswith("action") for event_type in event_types):
            kinds.add("actions")
        if any(_is_screenshot_evidence(event) for event in self.events):
            kinds.add("screenshots")
        if self.network_entries or any(event_type.startswith("network") for event_type in event_types):
            kinds.add("network")
        if any(event_type.startswith("console") for event_type in event_types):
            kinds.add("console")
        if any(event_type.startswith("model") or event_type == "decision" for event_type in event_types):
            kinds.add("model_decisions")
        return kinds

    @property
    def evidence(self) -> list[str]:
        return sorted(self.evidence_kinds())

    @property
    def trace_hash(self) -> str:
        return hash_payload(self.model_dump(mode="json", exclude={"metadata"}))

    def verify_chain(self) -> bool:
        previous_hash = ""
        for index, event in enumerate(self.events):
            if event.previous_hash != previous_hash:
                raise TraceIntegrityError(f"trace event {index} previous_hash mismatch")
            expected_hash = hash_payload(event.model_dump(exclude={"entry_hash"}))
            if event.entry_hash != expected_hash:
                raise TraceIntegrityError(f"trace event {index} entry_hash mismatch")
            previous_hash = event.entry_hash
        return True

    def scrubbed(self) -> "TraceEnvelope":
        """A copy that is safe to store: PII and URL tokens scrubbed from every string.

        The envelope the recorder returns keeps its observation, network entries and extracted data as the
        page gave them (secret-named keys aside), because the verifier checks those: scrubbing before the
        verdict turned a forbidden email into "[REDACTED]" and let a run pass. Whatever is written to disk
        or handed to the skill inducer goes through here first. Events are scrubbed when recorded.
        """
        bounds = _TraceReadBounds()
        scrubbed_events: list[TraceEvent] = []
        events_changed = False
        previous_hash = ""
        for event in self.events:
            new_payload = _redact_sensitive(event.payload, decision=True, bounds=bounds)
            if new_payload != event.payload or events_changed:
                events_changed = True
                rebuilt = event.model_copy(
                    update={"payload": new_payload, "previous_hash": previous_hash, "entry_hash": ""}
                ).with_hash()
                previous_hash = rebuilt.entry_hash
                scrubbed_events.append(rebuilt)
            else:
                previous_hash = event.entry_hash
                scrubbed_events.append(event)
        final_obs = _redact_sensitive(self.final_observation, bounds=bounds)
        net_entries = _redact_network_entries(self.network_entries, bounds=bounds)
        extracted = _redact_sensitive(self.extracted_data, strings=_scrub_urls_only, bounds=bounds)
        meta = _redact_sensitive(self.metadata, bounds=bounds)
        return self.model_copy(
            update={
                "events": scrubbed_events,
                "final_observation": final_obs,
                "network_entries": net_entries,
                "extracted_data": extracted,
                "metadata": meta,
                "read_cut": self.read_cut or bounds.cut,
            },
            deep=True,
        )

    def write_json(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(self.scrubbed().model_dump_json(indent=2), encoding="utf-8")
        tmp.replace(target)
        return target

    @classmethod
    def read_json(cls, path: str | Path) -> "TraceEnvelope":
        trace = cls.model_validate_json(Path(path).read_text(encoding="utf-8"))
        trace.verify_chain()
        return trace

    @classmethod
    def from_agent_result(
        cls,
        *,
        contract_hash: str,
        result: dict[str, Any],
        run_id: str | None = None,
    ) -> "TraceEnvelope":
        bounds = _TraceReadBounds()
        trace = cls(run_id=run_id or uuid.uuid4().hex[:12], contract_hash=contract_hash)
        previous_hash = ""
        final_observation: dict[str, Any] = {}
        previous_observation: dict[str, Any] = {}
        for index, step in enumerate(result.get("steps") or [], start=1):
            if isinstance(step, BaseModel):
                step = step.model_dump()
            decision = step.get("decision") or {}
            had_decision = bool(decision)  # before the flag below, which is not a decision
            withheld = _what_the_execution_withheld(step.get("execution"), decision=decision)
            if withheld and not decision.get("sensitive"):
                # The controller withheld the text as it ran, whatever the agent marked: the decision's copy says so
                # as the execution does, with its reason, and not as a mark the agent never made.
                decision = {**decision, **withheld}
            observation = step.get("observation") or {}
            # A step that carries the previous step's observation unchanged (the loop-guard takeover) saw nothing
            # newer, and must not replace the page that step's action left.
            if observation and observation != previous_observation:
                final_observation = observation
            previous_observation = observation
            # The page the action left behind is newer than the observation made before it; a later step's own
            # observation replaces it in turn. Read from the step's execution as it came, not the sensitive-flagged copy.
            after_page = _page_after(step.get("execution"))
            if after_page:
                final_observation = after_page
            flag = next((flag for flag in _SENSITIVE_FLAG_KEYS if decision.get(flag)), None)
            execution = _flag_sensitive_execution(step.get("execution"), flag) if flag else step.get("execution")
            payloads: list[tuple[str, dict[str, Any]]] = []
            # The orchestrator observes, then decides and acts, so the observation's screenshot is the page
            # before this step's action: it comes first, then the decision (the type the mock attempt records,
            # which meets a "model_decisions" requirement), then the action.
            screenshot = {key: observation[key] for key in _SCREENSHOT_KEYS if observation.get(key)}
            if screenshot:
                payloads.append(("screenshot", screenshot))
            if had_decision:
                payloads.append(("model_decision", {"decision": decision}))
            payloads.append(
                (
                    "action",
                    {
                        "status": step.get("status"),
                        "decision": decision,
                        "observation": observation,
                        "execution": execution,
                    },
                )
            )
            # The page after the action, when the action's result carries its screenshot.
            after = execution.get("after") if isinstance(execution, dict) else None
            after_shot = (
                {key: after[key] for key in _SCREENSHOT_KEYS if after.get(key)} if isinstance(after, dict) else {}
            )
            if after_shot:
                payloads.append(("screenshot", after_shot))
            for event_type, payload in payloads:
                event = TraceEvent(
                    run_id=trace.run_id,
                    step_idx=index,
                    event_type=event_type,
                    payload=_redact_sensitive(payload, decision=True, bounds=bounds),
                    previous_hash=previous_hash,
                ).with_hash()
                previous_hash = event.entry_hash
                trace.events.append(event)
        final_session = result.get("final_session") or {}
        if final_session:
            final_observation = {
                **final_observation,
                "url": final_session.get("current_url") or final_observation.get("url"),
                "title": final_session.get("title") or final_observation.get("title"),
            }
        trace.final_observation = _redact_sensitive(final_observation, strings=None, bounds=bounds)
        trace.read_cut = bounds.cut
        trace.metadata["source"] = "agent_result"
        return trace


class TraceRecorder:
    def __init__(self, root: str | Path, *, run_id: str, contract_hash: str, nest_run_dir: bool = True):
        self.root = Path(root)
        self.run_id = run_id
        self.contract_hash = contract_hash
        self.run_dir = self.root / "runs" / run_id if nest_run_dir else self.root
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.jsonl_path = self.run_dir / "trace.jsonl"
        self.db_path = self.root / "trace-index.sqlite3"
        self._previous_hash = ""
        self._read_cut = False
        self._startup_db()

    def append(self, event_type: str, payload: dict[str, Any], *, step_idx: int = 0) -> TraceEvent:
        bounds = _TraceReadBounds()
        event = TraceEvent(
            run_id=self.run_id,
            step_idx=step_idx,
            event_type=event_type,
            payload=_redact_sensitive(payload, decision=True, bounds=bounds),
            previous_hash=self._previous_hash,
        ).with_hash()
        if bounds.cut:
            self._read_cut = True
        with self.jsonl_path.open("a", encoding="utf-8") as handle:
            handle.write(event.model_dump_json() + "\n")
        self._insert_event(event)
        self._previous_hash = event.entry_hash
        return event

    def finalize(
        self,
        *,
        final_observation: dict[str, Any] | None = None,
        network_entries: list[dict[str, Any]] | None = None,
        extracted_data: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> TraceEnvelope:
        bounds = _TraceReadBounds()
        events = []
        if self.jsonl_path.exists():
            # On "\n" only: splitlines() also breaks at U+2028, U+2029 and U+0085, which an event's JSON holds raw.
            for line in self.jsonl_path.read_text(encoding="utf-8").split("\n"):
                if line.strip():
                    events.append(TraceEvent.model_validate_json(line))
        envelope = TraceEnvelope(
            run_id=self.run_id,
            contract_hash=self.contract_hash,
            events=events,
            final_observation=_redact_sensitive(final_observation or {}, strings=None, bounds=bounds),
            network_entries=_redact_network_entries(network_entries or [], strings=None, bounds=bounds),
            # The task's own output: its text is what the verifier checks, so only secret-named keys go.
            extracted_data=_redact_sensitive(extracted_data or {}, strings=None, bounds=bounds),
            metadata=_redact_sensitive(metadata or {}, strings=None, bounds=bounds),
            read_cut=self._read_cut or bounds.cut,
        )
        envelope.write_json(self.run_dir / "trace.json")
        return envelope

    def _startup_db(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS trace_events (
                    run_id TEXT NOT NULL,
                    step_idx INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    timestamp REAL NOT NULL,
                    entry_hash TEXT NOT NULL,
                    previous_hash TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_trace_events_run ON trace_events(run_id, step_idx)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_trace_events_type ON trace_events(event_type)")
            conn.commit()
        finally:
            conn.close()

    def _insert_event(self, event: TraceEvent) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO trace_events (
                    run_id, step_idx, event_type, timestamp, entry_hash, previous_hash, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.run_id,
                    event.step_idx,
                    event.event_type,
                    event.timestamp,
                    event.entry_hash,
                    event.previous_hash,
                    canonical_json(event.payload),
                ),
            )
            conn.commit()
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        return connect_sqlite(self.db_path, timeout=10)


_scrubber_for: tuple[object, PiiScrubber] | None = None


def _pii_scrubber() -> PiiScrubber:
    """The scrubber for the current settings, rebuilt whenever `get_settings()` returns a different object."""
    global _scrubber_for
    settings = get_settings()
    if _scrubber_for is None or _scrubber_for[0] is not settings:
        _scrubber_for = (settings, PiiScrubber.from_settings(settings))
    return _scrubber_for[1]


def _is_screenshot_evidence(event: TraceEvent) -> bool:
    """A screenshot event that points at an image. The mock attempt's {"available": False} one does not."""
    if not event.event_type.startswith("screenshot") or event.payload.get("available") is False:
        return False
    return any(event.payload.get(key) for key in _SCREENSHOT_KEYS)


def _flag_sensitive_execution(execution: Any, flag: str) -> Any:
    """The execution with the decision's ``flag`` (one of _SENSITIVE_FLAG_KEYS: the agent's `sensitive` mark, or the
    controller's `text_redacted`) on its target and its before/after snapshots.

    The target of a select_option is {**target, value, label, index} with no flag of its own, so the decision's flag
    has to reach it for _redact_sensitive to hide what was chosen. The input is not changed."""
    if not isinstance(execution, dict):
        return execution
    flagged = dict(execution)
    for key in ("target", "before", "after"):
        if isinstance(flagged.get(key), dict):
            flagged[key] = {**flagged[key], flag: True}
    return flagged


def _page_after(execution: Any) -> dict[str, Any]:
    """The page an action left behind, from its execution's `after`; empty when that observation did not succeed.

    A successful `after` is a full observation (pipeline._record_success). One that could not be read holds only the
    url and an `observation_error` or `snapshot_error`, and then the verifier is better served by the earlier page.
    """
    after = execution.get("after") if isinstance(execution, dict) else None
    if not isinstance(after, dict) or "text_excerpt" not in after:
        return {}
    if "observation_error" in after or "snapshot_error" in after:
        return {}
    return after


def _what_the_execution_withheld(execution: Any, *, decision: dict[str, Any] | None = None) -> dict[str, Any]:
    """What the execution's target (or a non-plain approval_required type approval) says of a text it withheld
    (`text_redacted`, and its `text_redacted_reason` where it has one), for the decision's copy; empty where none."""
    if not isinstance(execution, dict):
        return {}
    target = execution.get("target")
    if isinstance(target, dict) and target.get("text_redacted"):
        return {key: target[key] for key in ("text_redacted", "text_redacted_reason") if key in target}
    if isinstance(decision, dict) and decision.get("action") == "type":
        approval = execution.get("approval")
        if isinstance(approval, dict) and approval.get("field_read") in ("secret", "unread"):
            return {"text_redacted": True}
    return {}


def _scrub_string(value: str) -> str:
    """URLs through the URL scrubber wherever they sit in the string, the rest through the text scrubber."""
    return _map_urls(value, _scrub_url_and_path, _scrub_text)


def _scrub_text(text: str) -> str:
    return _pii_scrubber().text(text).text


def _scrub_urls_only(value: str) -> str:
    """The URL scrubber on URL-shaped parts of a string; every other character is kept."""
    return _map_urls(value, _scrub_url, str)


def _scrub_url(url: str) -> str:
    return scrub_url(url, _pii_scrubber(), URL_SCRUB_MAX_BYTES)[0]


def _scrub_url_and_path(url: str) -> str:
    """A URL (or the tail of one) with its query and fragment scrubbed, and its host and path read as text too."""
    scrubbed = _scrub_url(url)
    cut = min((index for index in (scrubbed.find("?"), scrubbed.find("#")) if index >= 0), default=len(scrubbed))
    scheme, separator, rest = scrubbed[:cut].partition("://")
    if not separator:
        scheme, rest = "", scrubbed[:cut]
    return f"{scheme}{separator}{_scrub_text(rest)}{scrubbed[cut:]}"


def _map_urls(value: str, on_url: Callable[[str], str], on_text: Callable[[str], str]) -> str:
    parts: list[str] = []
    position = 0
    for match in _URL_PATTERN.finditer(value):
        parts.append(on_text(value[position : match.start()]))
        parts.append(on_url(match.group()))
        position = match.end()
    parts.append(on_text(value[position:]))
    return "".join(parts)


def _redact_sensitive(
    value: Any,
    *,
    strings: Callable[[str], str] | None = _scrub_string,
    decision: bool = False,
    bounds: _TraceReadBounds | None = None,
    depth: int = 0,
) -> Any:
    """Redact secret-named keys and (with `strings`) rewrite every string.

    The typed text of a dict flagged sensitive is hidden too: its `text` and `text_preview` anywhere, and with
    `decision` (an event payload: the agent's decision and its action) its `value`, `label` and `username` as well.
    In page data (an observation, extracted data, and inside an event its `observation` and the execution's `before`
    and `after`) those three stay: a "sensitive" key a site's own data carries must not blank its neighbours. A
    sensitive select_option's own execution `target` is the action's, and keeps the action rule.
    """
    bounds = _TraceReadBounds() if bounds is None else bounds
    if depth > MAX_TRACE_DEPTH:
        bounds.cut = True
        return _REDACTED
    if isinstance(value, dict):
        flagged = any(value.get(flag) for flag in _SENSITIVE_FLAG_KEYS)
        typed_keys = _ACTION_TYPED_TEXT_KEYS if decision else _TYPED_TEXT_KEYS
        redacted: dict[Any, Any] = {}
        for key, item in value.items():
            if not bounds.take():
                redacted["_truncated"] = _REDACTED
                break
            clean_key = without_lone_surrogates(key) if isinstance(key, str) else key
            key_text = str(clean_key).lower()
            if record_withholds(str(clean_key), item):
                redacted[clean_key] = _REDACTED
            elif flagged and key_text in typed_keys:
                redacted[clean_key] = _REDACTED
            else:
                # The action rule stops at page data inside an event: its observation and the execution's snapshots.
                below = decision and key_text not in _PAGE_DATA_KEYS
                redacted[clean_key] = _redact_sensitive(
                    item, strings=strings, decision=below, bounds=bounds, depth=depth + 1
                )
        return redacted
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            if not bounds.take():
                out.append(_REDACTED)
                break
            out.append(_redact_sensitive(item, strings=strings, decision=decision, bounds=bounds, depth=depth + 1))
        return out
    if isinstance(value, str):
        clean_value = without_lone_surrogates(value)
        return strings(clean_value) if strings is not None else clean_value
    return value


def _redact_network_entries(
    entries: list[dict[str, Any]],
    *,
    strings: Callable[[str], str] | None = _scrub_string,
    bounds: _TraceReadBounds,
) -> list[dict[str, Any]]:
    """Redact `network_entries` while strictly preserving `list[dict[str, Any]]` schema when `bounds` cuts."""
    out: list[dict[str, Any]] = []
    for entry in entries:
        if not bounds.take():
            break
        if isinstance(entry, dict):
            redacted = _redact_sensitive(entry, strings=strings, decision=False, bounds=bounds, depth=1)
            if isinstance(redacted, dict):
                out.append(redacted)
    return out


def _scrub_strings(value: Any, strings: Callable[[str], str]) -> Any:
    """`value` with `strings` applied to every string it holds, at any depth; its keys are kept as they are."""
    if isinstance(value, dict):
        return {key: _scrub_strings(item, strings) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub_strings(item, strings) for item in value]
    if isinstance(value, str):
        return strings(value)
    return value
