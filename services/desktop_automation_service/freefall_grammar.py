"""Freefall-inspired Line-Command Grammar, 4-Mode Safety Gate & 6-Clock Timing Engine.

Ported and adapted for Windows / ORCHESTRA AI from the MIT-licensed Freefall project:
https://github.com/walidboulanouar/freefall (Copyright (c) Walid Boulanouar, MIT License).

Adds:
- 4 execution modes enforced in code: dry-run | background | drive | guide
- Line-command parser (click, double, scroll, type, press, open, circle, arrow, highlight, clear, say, done)
- Hard-deny safety gate (remote-script pipes, encoded PowerShell, destructive disk/shell commands)
- Confirmation gate for irreversible actions (delete, send, pay, submit, quit/close window)
- 6 per-action monotonic clocks (observation, transport, inference, dispatch, app_response, feedback)
- Instant scroll repeat window ("again" / "a little more" within 15s)
"""

from __future__ import annotations

import re
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any


class FreefallMode(StrEnum):
    DRY_RUN = "dry-run"
    BACKGROUND = "background"
    DRIVE = "drive"
    GUIDE = "guide"


GUIDE_ALLOWED_VERBS = frozenset({"say", "done", "note", "wait", "point", "circle", "arrow", "highlight", "clear"})
MUTATING_VERBS = frozenset({"click", "double", "drag", "scroll", "type", "press", "hold", "open"})
KNOWN_VERBS = GUIDE_ALLOWED_VERBS | MUTATING_VERBS | frozenset({"move", "release"})

# Hard-deny patterns adapted from Freefall safety/gate.py (MIT)
_HARD_DENY_RE = re.compile(
    r"(?:"
    r"rm\s+-[a-z]*r[a-z]*f|rm\s+-[a-z]*f[a-z]*r|\bsudo\b|\bmkfs\b|\bdd\s+if=|:\(\)\s*\{"
    r"|\b(?:curl|wget)\b[^\r\n]*\|\s*(?:ba|z|da|k|a)?sh\b"
    r"|\b(?:curl|wget)\b[^\r\n]*\|\s*(?:pwsh|powershell|python[0-9.]*)\b"
    r"|\b(?:pwsh|powershell)(?:\.exe)?\b[^\r\n]*(?:-enc|-encodedcommand)\b"
    r"|\bdiskpart\b|\bformat\s+[a-z]:|\breg\s+delete\b|\bbcdedit\b"
    r")",
    re.IGNORECASE,
)

# Irreversible actions that require explicit human confirmation
_CONFIRM_WORDS_RE = re.compile(
    r"\b(?:delete|erase|remove|uninstall|format|send\s+(?:email|mail|message)|purchase|buy|pay|checkout|submit\s+order|password|credential)\b",
    re.IGNORECASE,
)
_CONFIRM_COMBOS = frozenset({"alt+f4", "ctrl+w", "ctrl+q", "shift+delete", "ctrl+shift+delete"})

_SMART_QUOTES = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'"})
_REPEAT_WINDOW_S = 15.0


@dataclass
class FreefallCommand:
    verb: str
    args: dict[str, Any]
    raw: str


@dataclass
class SafetyDecision:
    verdict: str  # allow | confirm | deny | dry_run | mode_refused
    reason: str
    risk: str = "LOW"


@dataclass
class SixClockSample:
    command: str
    mode: str
    observation_ms: float = 0.0
    transport_ms: float = 0.0
    inference_ms: float = 0.0
    dispatch_ms: float = 0.0
    app_response_ms: float = 0.0
    feedback_ms: float = 0.0
    total_ms: float = 0.0
    ts: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        for k in ("observation_ms", "transport_ms", "inference_ms", "dispatch_ms", "app_response_ms", "feedback_ms", "total_ms"):
            d[k] = round(d[k], 1)
        return d


def _unquote(s: str) -> str:
    t = s.strip()
    if len(t) >= 2 and t[0] == t[-1] and t[0] in ('"', "'"):
        return t[1:-1].replace("\\n", "\n").replace("\\t", "\t").replace('\\"', '"').replace("\\\\", "\\")
    return t


def parse_line_command(line: str) -> FreefallCommand | None:
    """Parse one Freefall-style line command into a typed FreefallCommand."""
    cleaned = line.translate(_SMART_QUOTES).strip()
    cleaned = re.sub(r"^\s*(?:[-*•>]+\s*|\d+[.)]\s+|`+)", "", cleaned).rstrip("`").strip()
    if not cleaned:
        return None
    parts = cleaned.split(None, 1)
    verb = parts[0].lower()
    if verb == "write":
        verb = "type"
    elif verb in ("hotkey", "key", "keypress"):
        verb = "press"
    if verb not in KNOWN_VERBS:
        return None
    rest = parts[1].strip() if len(parts) > 1 else ""

    if verb in ("type", "say", "done", "note", "open"):
        return FreefallCommand(verb=verb, args={"text": _unquote(rest)}, raw=cleaned)
    if verb == "press":
        return FreefallCommand(verb=verb, args={"combo": rest.lower().strip()}, raw=cleaned)
    if verb == "clear":
        return FreefallCommand(verb=verb, args={}, raw=cleaned)
    if verb in ("click", "double", "move"):
        nums = re.findall(r"-?\d+", rest)
        btn = "right" if "right" in rest.lower() else ("middle" if "middle" in rest.lower() else "left")
        x = int(nums[0]) if len(nums) >= 1 else None
        y = int(nums[1]) if len(nums) >= 2 else None
        return FreefallCommand(verb=verb, args={"x": x, "y": y, "button": btn}, raw=cleaned)
    if verb == "scroll":
        nums = re.findall(r"-?\d+", rest)
        dy = int(nums[3]) if len(nums) >= 4 else (int(nums[0]) if len(nums) >= 1 else 360)
        return FreefallCommand(verb=verb, args={"dy": dy}, raw=cleaned)
    if verb == "circle":
        nums = re.findall(r"-?\d+", rest)
        x = int(nums[0]) if len(nums) >= 1 else 200
        y = int(nums[1]) if len(nums) >= 2 else 200
        r = int(nums[2]) if len(nums) >= 3 else 40
        return FreefallCommand(verb=verb, args={"x": x, "y": y, "r": r}, raw=cleaned)
    if verb == "arrow":
        nums = re.findall(r"-?\d+", rest)
        x1 = int(nums[0]) if len(nums) >= 1 else 100
        y1 = int(nums[1]) if len(nums) >= 2 else 100
        x2 = int(nums[2]) if len(nums) >= 3 else 240
        y2 = int(nums[3]) if len(nums) >= 4 else 200
        return FreefallCommand(verb=verb, args={"x1": x1, "y1": y1, "x2": x2, "y2": y2}, raw=cleaned)
    if verb == "highlight":
        nums = re.findall(r"-?\d+", rest)
        x = int(nums[0]) if len(nums) >= 1 else 120
        y = int(nums[1]) if len(nums) >= 2 else 120
        w = int(nums[2]) if len(nums) >= 3 else 160
        h = int(nums[3]) if len(nums) >= 4 else 48
        return FreefallCommand(verb=verb, args={"x": x, "y": y, "w": w, "h": h}, raw=cleaned)
    if verb == "point":
        nums = re.findall(r"-?\d+", rest)
        label_m = re.search(r'"([^"]*)"', rest)
        return FreefallCommand(
            verb=verb,
            args={
                "x": int(nums[0]) if len(nums) >= 1 else 300,
                "y": int(nums[1]) if len(nums) >= 2 else 200,
                "label": label_m.group(1) if label_m else rest,
            },
            raw=cleaned,
        )
    return FreefallCommand(verb=verb, args={"raw": rest}, raw=cleaned)


def evaluate_safety_gate(cmd: FreefallCommand, *, mode: FreefallMode) -> SafetyDecision:
    """Enforce Freefall hard-deny rules, mode boundaries, and confirmation gates in code."""
    text_blob = f"{cmd.raw} {cmd.args.get('text', '')} {cmd.args.get('combo', '')}"
    if _HARD_DENY_RE.search(text_blob):
        return SafetyDecision(verdict="deny", reason="Blocked by Freefall hard-deny safety rule (dangerous shell/remote-script).", risk="HIGH")

    # Guide mode refuses every acting verb in code — shows & explains only!
    if mode == FreefallMode.GUIDE and cmd.verb not in GUIDE_ALLOWED_VERBS:
        return SafetyDecision(verdict="mode_refused", reason=f"Guide mode refuses mutating command '{cmd.verb}'. Switch to Background or Drive to act.", risk="LOW")

    if cmd.verb == "press" and cmd.args.get("combo", "") in _CONFIRM_COMBOS:
        return SafetyDecision(verdict="confirm", reason=f"Closing/destructive shortcut '{cmd.args.get('combo')}' requires confirmation.", risk="HIGH")

    if cmd.verb in ("type", "open", "click") and _CONFIRM_WORDS_RE.search(text_blob):
        return SafetyDecision(verdict="confirm", reason=f"Action matches irreversible keyword check ('{cmd.raw[:60]}').", risk="HIGH")

    if mode == FreefallMode.DRY_RUN:
        return SafetyDecision(verdict="dry_run", reason="Dry-run mode: planned and previewed without posting OS input.", risk="LOW")

    return SafetyDecision(verdict="allow", reason="Passed Freefall safety gate.", risk="LOW")


class FreefallEngine:
    """Tracks active Freefall mode, 6-clock timings, repeat-scroll state, and per-app notes."""

    def __init__(self) -> None:
        self.mode: FreefallMode = FreefallMode.DRIVE
        self.clocks: deque[SixClockSample] = deque(maxlen=60)
        self.last_scroll: tuple[float, int] | None = None  # (monotonic_ts, dy)
        self.app_notes: dict[str, list[str]] = {}

    def set_mode(self, mode_str: str) -> FreefallMode:
        self.mode = FreefallMode(mode_str.strip().lower())
        return self.mode

    def record_scroll(self, dy: int) -> None:
        self.last_scroll = (time.monotonic(), int(dy))

    def get_repeat_scroll(self, *, scale: float = 1.0) -> int | None:
        if self.last_scroll is None:
            return None
        ts, dy = self.last_scroll
        if (time.monotonic() - ts) > _REPEAT_WINDOW_S:
            return None
        return max(-2400, min(2400, int(round(dy * scale))))

    def record_clock(self, sample: SixClockSample) -> dict[str, Any]:
        self.clocks.appendleft(sample)
        return sample.to_dict()

    def recent_clocks(self, limit: int = 20) -> list[dict[str, Any]]:
        return [c.to_dict() for c in list(self.clocks)[:limit]]

    def add_app_note(self, app_name: str, note: str) -> list[str]:
        key = app_name.strip().lower()
        items = self.app_notes.setdefault(key, [])
        cleaned = note.strip()[:240]
        if cleaned and cleaned not in items:
            items.append(cleaned)
            if len(items) > 5:
                items.pop(0)
        return list(items)

    def remove_app_notes(self, app_name: str) -> bool:
        return self.app_notes.pop(app_name.strip().lower(), None) is not None

    def status(self) -> dict[str, Any]:
        return {
            "mode": self.mode.value,
            "modes": [m.value for m in FreefallMode],
            "clock_samples": len(self.clocks),
            "app_notes": self.app_notes,
            "source_repo": "https://github.com/walidboulanouar/freefall",
            "license": "MIT",
        }
