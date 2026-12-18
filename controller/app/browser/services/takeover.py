from __future__ import annotations

from typing import Any

from ...action_records import write_record
from ...approval_execution import tool_call_effect_started
from ...utils import utc_now
from .remote_access import TAKEOVER_NOTE

# The response hands these to whoever opens the desktop; the record on disk (served under /artifacts) does not keep them.
_LINK_FIELDS = frozenset({"takeover_url", "remote_access"})


class BrowserTakeoverService:
    def __init__(self, manager: Any) -> None:
        self.manager = manager

    async def request(self, session_id: str, reason: str) -> dict[str, Any]:
        manager = self.manager
        session = await manager.get_session(session_id)
        payload = {
            "session": await manager._session_summary(session),
            "reason": reason,
            "takeover_url": manager._current_takeover_url(session),
            "remote_access": manager.remote_access.session_info(session),
            "message": (
                "Human takeover requested. Open the noVNC URL to continue visually."
                if session.isolation_mode == "docker_ephemeral"
                else "Human takeover requested. Open the noVNC URL to continue visually. In this POC, takeover is global to the single browser desktop."
            ),
        }
        if session.isolation_mode == "docker_ephemeral":
            # Its own noVNC password reaches the person only by a path the model cannot call (NAV-14).
            payload["takeover_note"] = TAKEOVER_NOTE
        line = {
            "timestamp": utc_now(),
            "action": "request_human_takeover",
            **{key: value for key, value in payload.items() if key not in _LINK_FIELDS},
            "session": {key: value for key, value in payload["session"].items() if key not in _LINK_FIELDS},
        }

        async def writes() -> None:
            tool_call_effect_started()
            await manager._append_jsonl(session.artifact_dir / "actions.jsonl", line)
            await manager.audit.append(
                event_type="takeover_requested",
                status="ok",
                action="request_human_takeover",
                session_id=session.id,
                details={"reason": reason},
            )
            await manager._record_witness_receipt(
                session,
                event_type="control",
                status="ok",
                action="request_human_takeover",
                action_class="control",
                target={"reason": reason},
            )

        # One unit a cancellation does not cut short, after the session's record still being written (an action's
        # behind its cancellation), as an action's record is.
        await write_record(session, writes)
        payload["session"] = await manager._session_summary(session)
        await manager._persist_session_after_action(session, "request_human_takeover")
        return payload
