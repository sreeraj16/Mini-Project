"""Persistent global Emergency Stop (E-STOP) controller for desktop automation."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from packages.contracts.errors import EmergencyStopActiveError


class EmergencyStopController:
    """Atomic file-backed E-STOP state shared across local processes."""

    def __init__(self, flag_path: str | Path) -> None:
        self.flag_path = Path(flag_path)
        self.flag_path.parent.mkdir(parents=True, exist_ok=True)

    def is_active(self) -> bool:
        return self.flag_path.exists()

    def status(self) -> dict[str, Any]:
        if not self.flag_path.exists():
            return {"active": False, "details": None}
        try:
            details = json.loads(self.flag_path.read_text(encoding="utf-8"))
        except Exception:
            details = {"raw": "flag_present"}
        return {"active": True, "details": details}

    def trigger(self, reason: str, triggered_by: str) -> dict[str, Any]:
        payload = {
            "active": True,
            "reason": reason,
            "triggered_by": triggered_by,
            "triggered_at": datetime.now(UTC).isoformat(),
        }
        tmp = self.flag_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self.flag_path)
        return payload

    def reset(self, reason: str, reset_by: str) -> dict[str, Any]:
        was_active = self.is_active()
        if was_active:
            self.flag_path.unlink(missing_ok=True)
        return {
            "active": False,
            "was_active": was_active,
            "reason": reason,
            "reset_by": reset_by,
            "reset_at": datetime.now(UTC).isoformat(),
        }

    def assert_not_stopped(self) -> None:
        if self.is_active():
            info = self.status().get("details") or {}
            raise EmergencyStopActiveError(
                f"Emergency Stop is active (triggered_by={info.get('triggered_by', 'unknown')}, "
                f"reason={info.get('reason', 'unspecified')})."
            )
