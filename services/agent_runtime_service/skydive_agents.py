"""Real Continuous Multi-Task Agentic Skydive & Voice Engine.

Features:
- Understands compound multi-step commands:
    "open notepad and write Hello world and then open calculator and take a screenshot"
- Handles synonyms naturally: write / type / enter / add line / put / paste / note
- Maintains continuous per-user session context (remembers last_active_app, e.g., Notepad!)
  so a follow-up like "write second line" automatically focuses Notepad and types it!
- Supports mid-execution instruction injection queue (user can inject extra steps at any time!)
- Every step runs through cooperating agents:
    voice_assistant -> security_policy -> orchestrator -> (desktop / rag / workflow) -> validation
"""

from __future__ import annotations

import ast
import asyncio
import operator
import re
import time
import urllib.parse
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.enums import AuditOutcome, MemoryLayer, RiskLevel, TaskStatus, TrustLevel
from packages.contracts.events import EventEnvelope, EventType
from packages.core.db_models import AuthorizedFolderScopeRow, WorkflowExecutionRow
from packages.core.ports import LLMProviderPort, MessageBrokerPort
from packages.core.security import detect_prompt_injection_signals
from services.desktop_automation_service.jiwa_engine import (
    normalize_hinglish_command,
    parse_side_by_side_command,
    parse_snap_target_command,
)
from services.desktop_automation_service.service import DesktopAutomationService, get_system_telemetry
from services.memory_service.service import MemoryService
from services.observability_service.service import AuditService
from services.orchestrator_service.service import OrchestratorService
from services.rag_service.service import RagService

_PREFIX_RE = re.compile(
    r"^(hey\s+orchestra[,\s]*|ok\s+orchestra[,\s]*|hi\s+orchestra[,\s]*|orchestra[,\s]*|please\s+|can\s+you\s+|could\s+you\s+|would\s+you\s+|just\s+|i\s+want\s+you\s+to\s+)+",
    re.IGNORECASE,
)
_SUFFIX_RE = re.compile(r"\s+(for\s+me|please|now|right\s+now|thank\s+you|thanks)$", re.IGNORECASE)

_MULTI_STEP_GOAL_RE = re.compile(
    r"\b(csv|analyz\w*|analys\w*|monthly\s+totals?|excel\s+workbook|workbook|xlsx|with\s+(?:useful\s+)?charts?|word\s+report|word\s+summary|docx|output\s+folder|save\s+everything|save\s+both|draft\s+an?\s+email|project\s+guide|find\s+the\s+.*files|organize\s+(?:my|the)\s+folder)\b",
    re.IGNORECASE,
)

# Popular websites addressable directly by voice ("open YouTube", "open Gmail", "open GitHub")
_WEB_SITE_MAP: dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "chatgpt": "https://chatgpt.com",
    "chat gpt": "https://chatgpt.com",
    "claude": "https://claude.ai",
    "gemini": "https://gemini.google.com",
    "perplexity": "https://www.perplexity.ai",
    "notion": "https://www.notion.so",
    "canva": "https://www.canva.com",
    "figma": "https://www.figma.com",
    "wikipedia": "https://www.wikipedia.org",
    "maps": "https://maps.google.com",
    "google maps": "https://maps.google.com",
    "linkedin": "https://www.linkedin.com",
    "drive": "https://drive.google.com",
    "google drive": "https://drive.google.com",
    "google docs": "https://docs.google.com",
    "google sheets": "https://sheets.google.com",
    "google slides": "https://slides.google.com",
    "netflix": "https://www.netflix.com",
    "amazon": "https://www.amazon.com",
    "reddit": "https://www.reddit.com",
    "stackoverflow": "https://stackoverflow.com",
    "stack overflow": "https://stackoverflow.com",
    "twitter": "https://x.com",
    "instagram": "https://www.instagram.com",
    "whatsapp web": "https://web.whatsapp.com",
}

_KNOWN_FOLDER_KEYS = {
    "downloads",
    "download",
    "documents",
    "my documents",
    "desktop",
    "pictures",
    "photos folder",
    "videos",
    "music folder",
    "home",
}


def _safe_eval_math(expr: str) -> float | None:
    """Safe AST-only arithmetic evaluator (zero eval(), never runs code!)."""
    cleaned = expr.lower().strip()
    cleaned = re.sub(r"^(?:what\s+is|what's|calculate|compute|solve)\s+", "", cleaned)
    cleaned = cleaned.replace("percent of", "* 0.01 *").replace("% of", "* 0.01 *")
    cleaned = cleaned.replace("multiplied by", "*").replace("times", "*").replace(" x ", " * ")
    cleaned = cleaned.replace("divided by", "/").replace("over", "/")
    cleaned = cleaned.replace("plus", "+").replace("minus", "-")
    cleaned = cleaned.replace(",", "").strip("?.! ")
    if not re.fullmatch(r"[\d\.\s\+\-\*/\(\)]+", cleaned):
        return None
    ops = {
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        ast.Div: operator.truediv,
        ast.USub: operator.neg,
        ast.UAdd: operator.pos,
    }
    try:
        tree = ast.parse(cleaned, mode="eval")
        def _eval(node: ast.AST) -> float:
            if isinstance(node, ast.Expression):
                return _eval(node.body)
            if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
                return float(node.value)
            if isinstance(node, ast.BinOp) and type(node.op) in ops:
                return float(ops[type(node.op)](_eval(node.left), _eval(node.right)))
            if isinstance(node, ast.UnaryOp) and type(node.op) in ops:
                return float(ops[type(node.op)](_eval(node.operand)))
            raise ValueError("unsupported")
        return round(_eval(tree), 4)
    except Exception:
        return None


# Verbs that clearly start a new chained desktop step (includes "and ask it to", "and tell it to", "and have it")
_STEP_SPLIT_RE = re.compile(
    r"\s+(?:and\s+then|then|after\s+that|next|also)\s+|,\s*(?:and\s+then|then|and|also)\s+|\s+and\s+(?:(?:ask|tell|have)\s+(?:it|him|her|them)\s+to\s+(?=(?:write|draft|compose|generate|create|explain|summarize|summarise|answer|solve|help|make))|(?=(?:open|launch|start|write|type|enter|draft|compose|generate|add\s+line|add\s+text|dictate|paste|save|select\s+all|undo|redo|clear|bold|italic|underline|find|replace|print|zoom|new\s+tab|close\s+tab|next\s+tab|previous\s+tab|refresh|reload|go\s+back|go\s+forward|press|hit|scroll|page\s+(?:up|down)|new\s+line|click|double\s+click|right\s+click|read\s+screen|snap|lock|focus|switch\s+to|switch\s+window|alt\s+tab|show\s+desktop|minimize|maximize|close|take\s+a?\s*screenshot|capture|list\s+windows|check\s+(?:ram|cpu|disk|system)|volume|mute|unmute|copy|go\s+to|google|ask\s+rag|calculate|what\s+is)\b))",
    re.IGNORECASE,
)

# Short explicit allowlist for valid 1-2 word voice/text commands
_SHORT_ALLOWED_COMMANDS = frozenset({
    "undo", "redo", "save", "close", "approve", "stop", "pause", "resume", "continue",
    "skip", "cancel", "copy", "paste", "cut", "enter", "tab", "escape", "backspace",
    "delete", "bold", "italic", "underline", "refresh", "reload", "print", "find",
    "help", "hello", "hi", "hey", "thanks", "mute", "unmute", "screenshot", "capture",
    "save it", "select all", "clear all", "go back", "go forward", "new tab", "close tab",
    "next tab", "alt tab", "show desktop", "scroll down", "scroll up", "page down", "page up",
    "volume up", "volume down", "read screen", "list windows", "take control", "close popup",
    "dismiss popup", "emergency stop", "stop listening",
})

_WEB_ASK_RE = re.compile(
    r"^(?:open|launch|go\s+to)\s+([a-z0-9\s\.]+?)\s+and\s+(?:ask|tell|have)\s+(?:it|them|him|her)\s+to\s+(.+)$",
    re.IGNORECASE | re.DOTALL,
)


def extract_web_app_prompt(utterance: str) -> tuple[str, str, str] | None:
    """Detect 'open <web-app> and ask it to <instruction>' cleanly.
    Returns (app_label, url, instruction) or None.
    """
    m = _WEB_ASK_RE.match(utterance.strip().rstrip(".,!?;:"))
    if not m:
        return None
    raw_app = m.group(1).strip().lower()
    raw_app = raw_app.removeprefix("the ").removeprefix("my ").strip()
    instruction = m.group(2).strip()
    if raw_app in _WEB_SITE_MAP:
        return raw_app, _WEB_SITE_MAP[raw_app], instruction
    if any(d in raw_app for d in (".com", ".ai", ".io", ".org", ".dev")) and " " not in raw_app:
        url = raw_app if raw_app.startswith(("http://", "https://")) else f"https://{raw_app}"
        return raw_app, url, instruction
    return None

_WRITE_PREFIX_RE = re.compile(
    r"^(?:write|type|enter|put|paste|add\s+line|add\s+text|say|dictate|insert|draft|compose|generate|create)(?:\s+(?:in|into)\s+(?:it|this|notepad|word|excel|chrome|edge|document|file))?\s*[:\-]?\s+(.+)$",
    re.IGNORECASE | re.DOTALL,
)

_TELEMETRY_RE = re.compile(
    r"\b(?:system\s+info|cpu|ram|memory\s+usage|disk\s+space|pc\s+status|specs|battery|what\s+time|date\s+today)\b",
    re.IGNORECASE,
)
_SETTINGS_RE = re.compile(
    r"\b(?:display\s+settings|sound\s+settings|wifi\s+settings|wi-fi\s+settings|bluetooth\s+settings|windows\s+update|open\s+settings|settings)\b",
    re.IGNORECASE,
)

# Clear generative writing patterns (NOT literal dictation!)
_GENERATIVE_VERB_RE = re.compile(r"^(?:draft|compose|generate)\b", re.IGNORECASE)
_GENERATIVE_TOPIC_RE = re.compile(
    r"\b(?:leave\s+application|sick\s+leave|medical\s+leave|leave\s+letter|resignation(?:\s+letter)?|cover\s+letter|resume|cv|bio|essay|paragraph|story|poem|speech|article|blog(?:\s+post)?|email|mail|apology(?:\s+letter|\s+note)?|invitation|thank[\s\-]you\s+(?:note|letter|email)|proposal|summary|agenda|memo|script|(?:c|c\+\+|cpp|python|java|javascript|js|html|css|sql|rust|go|typescript|ts)\s+(?:script|code|program|function|app|snippet)|html\s+page|sql\s+query|program|code|algorithm|todo\s+list|to-do\s+list|checklist|outline|tweet|linkedin\s+post|caption|faq|guide|application\s+to|letter\s+to|message\s+to|note\s+about|notes\s+about|report\s+about|report\s+on|instructions\s+for)\b",
    re.IGNORECASE,
)


def classify_typing_mode(step: str) -> tuple[str, str]:
    """Distinguish literal typing ('type \"hello world\"') from generative writing ('write a leave application to my HR').

    Returns ('literal', exact_text) or ('generative', prompt_body).
    """
    raw = step.strip()
    m = _WRITE_PREFIX_RE.match(raw)
    if not m:
        return "literal", raw
    body = m.group(1).strip()
    # Explicitly quoted text is ALWAYS literal
    if len(body) >= 2 and body[0] == body[-1] and body[0] in ('"', "'"):
        return "literal", body[1:-1]
    # Explicit literal verbs (type / enter / paste / add line / insert / put / dictate / say)
    low = raw.lower()
    if low.startswith(("type ", "enter ", "paste ", "add line", "add text", "insert ", "put ", "dictate ", "say ")):
        if "email" in low and ("draft" in low or "to " in low or "about " in low or "for " in low):
            return "generative", body
        return "literal", body
    # Verbs draft/compose/generate are generative unless quoted
    if _GENERATIVE_VERB_RE.match(low):
        return "generative", body
    # 'write ...' is generative if it asks for a document/letter/script/email/etc. or 'write a/an ... to/for/about ...'
    if low.startswith("write"):
        if _GENERATIVE_TOPIC_RE.search(body):
            return "generative", body
        if re.match(r"^(?:a|an|my|the)\s+\w+", body, re.IGNORECASE) and re.search(r"\b(?:to|for|about|explaining|describing|on)\b", body, re.IGNORECASE):
            return "generative", body
    return "literal", body


def _generate_structured_template(prompt: str) -> str:
    """Honest, deterministic ready-to-paste template generator when no external LLM key is configured."""
    low = prompt.lower()
    today = datetime.now().strftime("%B %d, %Y")
    if "leave" in low and ("application" in low or "letter" in low or "request" in low or "hr" in low):
        return (
            f"Date: {today}\n\n"
            "To,\n"
            "The HR Manager,\n"
            "[Company Name]\n\n"
            "Subject: Leave Application\n\n"
            "Dear Sir/Madam,\n\n"
            "I am writing to formally request leave from [Start Date] to [End Date] "
            "due to [personal/medical/family reasons]. I have completed my urgent deliverables "
            "and coordinated with my team to ensure smooth handover during my absence.\n\n"
            "I will remain reachable by phone/email for any critical matters and will resume "
            "work on [Return Date]. I kindly request your approval of my leave.\n\n"
            "Thank you for your consideration.\n\n"
            "Sincerely,\n"
            "[Your Name]\n"
            "[Your Role / Employee ID]"
        )
    if "python" in low or "script" in low or "code" in low or "function" in low:
        return (
            f'"""Generated template for: {prompt.strip()}"""\n\n'
            "from __future__ import annotations\n\n\n"
            "def main() -> None:\n"
            f'    print("Task ready: {prompt.strip()}")\n'
            "    # TODO: Add domain-specific logic here\n\n\n"
            'if __name__ == "__main__":\n'
            "    main()\n"
        )
    if any(k in low for k in ("email", "mail", "letter", "message", "apology", "thank")):
        subject = prompt.strip().capitalize()[:80]
        return (
            f"Subject: {subject}\n\n"
            "Dear [Recipient Name],\n\n"
            f"I hope this message finds you well. I am writing regarding: {prompt.strip()}.\n\n"
            "[Add key details, dates, or requested next steps here.]\n\n"
            "Please let me know if you need any additional information.\n\n"
            "Best regards,\n"
            "[Your Name]"
        )
    if any(k in low for k in ("agenda", "todo", "to-do", "checklist", "plan", "outline")):
        return (
            f"{prompt.strip().title()}\n"
            f"Generated: {today}\n"
            + "=" * 40
            + "\n\n"
            "1. Objective & Scope\n"
            "   - Define key outcome and success criteria\n"
            "2. Action Items\n"
            "   - [ ] Priority 1: [Add detail]\n"
            "   - [ ] Priority 2: [Add detail]\n"
            "   - [ ] Priority 3: [Add detail]\n"
            "3. Timeline & Review\n"
            "   - Target completion: [Date]\n"
        )
    return (
        f"{prompt.strip().title()}\n"
        f"Date: {today}\n"
        + "-" * 40
        + "\n\n"
        f"Overview:\nThis draft addresses: {prompt.strip()}.\n\n"
        "Key Points:\n"
        "- Point 1: [Summarize context]\n"
        "- Point 2: [Add supporting facts]\n"
        "- Point 3: [State recommended action]\n\n"
        "Conclusion:\n[Add closing remarks or next steps.]"
    )

# Named natural-language keyboard shortcuts & navigation keys (hands-free control of ANY Windows app!)
_SHORTCUT_MAP: dict[str, tuple[str, dict[str, bool], str]] = {
    "press enter": ("enter", {}, "Enter"),
    "hit enter": ("enter", {}, "Enter"),
    "enter": ("enter", {}, "Enter"),
    "new line": ("enter", {}, "New Line"),
    "next line": ("enter", {}, "New Line"),
    "press escape": ("escape", {}, "Escape"),
    "escape": ("escape", {}, "Escape"),
    "press tab": ("tab", {}, "Tab"),
    "next field": ("tab", {}, "Tab"),
    "press space": ("space", {}, "Space"),
    "backspace": ("backspace", {}, "Backspace"),
    "press backspace": ("backspace", {}, "Backspace"),
    "delete": ("delete", {}, "Delete"),
    "press delete": ("delete", {}, "Delete"),
    "save": ("s", {"ctrl": True}, "Save (Ctrl+S)"),
    "save it": ("s", {"ctrl": True}, "Save (Ctrl+S)"),
    "save file": ("s", {"ctrl": True}, "Save (Ctrl+S)"),
    "save this": ("s", {"ctrl": True}, "Save (Ctrl+S)"),
    "save document": ("s", {"ctrl": True}, "Save (Ctrl+S)"),
    "save as": ("s", {"ctrl": True, "shift": True}, "Save As (Ctrl+Shift+S)"),
    "select all": ("a", {"ctrl": True}, "Select All (Ctrl+A)"),
    "copy it": ("c", {"ctrl": True}, "Copy (Ctrl+C)"),
    "copy that": ("c", {"ctrl": True}, "Copy (Ctrl+C)"),
    "paste": ("v", {"ctrl": True}, "Paste (Ctrl+V)"),
    "paste it": ("v", {"ctrl": True}, "Paste (Ctrl+V)"),
    "cut": ("x", {"ctrl": True}, "Cut (Ctrl+X)"),
    "cut it": ("x", {"ctrl": True}, "Cut (Ctrl+X)"),
    "undo": ("z", {"ctrl": True}, "Undo (Ctrl+Z)"),
    "undo that": ("z", {"ctrl": True}, "Undo (Ctrl+Z)"),
    "redo": ("y", {"ctrl": True}, "Redo (Ctrl+Y)"),
    "find": ("f", {"ctrl": True}, "Find (Ctrl+F)"),
    "replace": ("h", {"ctrl": True}, "Replace (Ctrl+H)"),
    "print": ("p", {"ctrl": True}, "Print (Ctrl+P)"),
    "print it": ("p", {"ctrl": True}, "Print (Ctrl+P)"),
    "bold": ("b", {"ctrl": True}, "Bold (Ctrl+B)"),
    "italic": ("i", {"ctrl": True}, "Italic (Ctrl+I)"),
    "underline": ("u", {"ctrl": True}, "Underline (Ctrl+U)"),
    "zoom in": ("plus", {"ctrl": True}, "Zoom In"),
    "zoom out": ("minus", {"ctrl": True}, "Zoom Out"),
    "new file": ("n", {"ctrl": True}, "New File (Ctrl+N)"),
    "new window": ("n", {"ctrl": True}, "New Window (Ctrl+N)"),
    "new tab": ("t", {"ctrl": True}, "New Tab (Ctrl+T)"),
    "close tab": ("w", {"ctrl": True}, "Close Tab (Ctrl+W)"),
    "reopen tab": ("t", {"ctrl": True, "shift": True}, "Reopen Tab"),
    "next tab": ("tab", {"ctrl": True}, "Next Tab"),
    "previous tab": ("tab", {"ctrl": True, "shift": True}, "Previous Tab"),
    "refresh": ("f5", {}, "Refresh (F5)"),
    "reload": ("f5", {}, "Reload (F5)"),
    "go back": ("left", {"alt": True}, "Back (Alt+Left)"),
    "go forward": ("right", {"alt": True}, "Forward (Alt+Right)"),
    "switch window": ("tab", {"alt": True}, "Switch Window (Alt+Tab)"),
    "next window": ("tab", {"alt": True}, "Switch Window (Alt+Tab)"),
    "alt tab": ("tab", {"alt": True}, "Switch Window (Alt+Tab)"),
    "show desktop": ("d", {"win": True}, "Show Desktop (Win+D)"),
    "minimize all": ("d", {"win": True}, "Minimize All (Win+D)"),
    "open start menu": ("win", {}, "Start Menu"),
    "start menu": ("win", {}, "Start Menu"),
    "snap left": ("left", {"win": True}, "Snap Window Left (Win+Left)"),
    "snap window left": ("left", {"win": True}, "Snap Window Left (Win+Left)"),
    "snap right": ("right", {"win": True}, "Snap Window Right (Win+Right)"),
    "snap window right": ("right", {"win": True}, "Snap Window Right (Win+Right)"),
    "snap up": ("up", {"win": True}, "Snap Window Up (Win+Up)"),
    "full screen": ("f11", {}, "Full Screen (F11)"),
    "page down": ("page_down", {}, "Page Down"),
    "page up": ("page_up", {}, "Page Up"),
    "go to top": ("home", {"ctrl": True}, "Top of Document"),
    "go to bottom": ("end", {"ctrl": True}, "Bottom of Document"),
    "arrow up": ("up", {}, "Up Arrow"),
    "arrow down": ("down", {}, "Down Arrow"),
    "arrow left": ("left", {}, "Left Arrow"),
    "arrow right": ("right", {}, "Right Arrow"),
    "close active window": ("f4", {"alt": True}, "Close Window (Alt+F4)"),
}


@dataclass
class ContinuousSessionState:
    user_id: str
    last_active_app: str | None = None
    last_workflow_id: str | None = None
    has_typed_in_active_app: bool = False
    is_executing: bool = False
    cancel_requested: bool = False
    exec_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    injected_queue: deque[str] = field(default_factory=deque)
    recent_turns: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=25))
    diagnostics: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=40))


def _clean_utterance(raw: str) -> str:
    txt = normalize_hinglish_command(raw).strip().rstrip(".,!?;:").strip()
    txt = _PREFIX_RE.sub("", txt).strip()
    txt = _SUFFIX_RE.sub("", txt).strip()
    return txt or raw.strip()


def _is_multi_step_goal(utterance: str) -> bool:
    low = utterance.lower()
    # Simple Notepad/app dictation, generative writing, or shortcut commands MUST stay desktop actions, never CSV workflow!
    if re.match(r"^(?:write|type|enter|draft|compose|generate|save|press|select|undo|redo|scroll)\b", low) and not any(
        k in low for k in ("csv", "excel", "workbook", "xlsx", "output folder", "word report", "word summary", "docx")
    ):
        return False
    hits = _MULTI_STEP_GOAL_RE.findall(utterance)
    return len(hits) >= 2 or any(
        k in low
        for k in ("csv", "excel workbook", "monthly total", "word report", "word summary", "output folder", "draft an email", "analyse", "analyze")
    )


def split_continuous_steps(utterance: str) -> list[str]:
    """Break natural multi-task instructions into an ordered list of executable agent steps."""
    # Preserve 'open <web-app> and ask it to <instruction>' as one atomic web_stage_prompt step
    if extract_web_app_prompt(utterance) is not None:
        return [utterance.strip()]
    if _is_multi_step_goal(utterance):
        return [utterance]
    parts = _STEP_SPLIT_RE.split(utterance)
    steps = [p.strip().rstrip(".;").strip() for p in parts if p and p.strip()]
    return steps[:10] if steps else [utterance]


def _is_ambiguous_fragment(step: str) -> bool:
    """Detect misheard/trailing STT fragments ('Hindi', 'Jai Sampath', 'Aashiqui 2 write a prompt for')."""
    low = step.lower().strip().rstrip(".,!?;:")
    if not low:
        return True
    if low in _SHORT_ALLOWED_COMMANDS:
        return False
    words = low.split()
    # Trailing preposition with no object (e.g., "Aashiqui 2 write a prompt for")
    if len(words) >= 2 and words[-1] in ("for", "to", "with", "about", "of", "and", "the", "a", "an", "in"):
        return True
    # 1-2 word utterance with no known command prefix/keyword
    if len(words) <= 2:
        known_starts = (
            "open", "launch", "start", "run", "write", "type", "enter", "draft", "compose",
            "generate", "focus", "switch", "click", "scroll", "minimize", "maximize", "restore",
            "close", "copy", "google", "youtube", "rag", "ask", "go", "snap", "lock", "play",
            "highlight", "press", "save", "undo", "redo", "delete", "approve", "stop", "pause",
            "resume", "skip", "cancel", "list", "show", "take", "check", "read", "clear", "new",
        )
        if not words[0].startswith(known_starts):
            return True
    return False


def _extract_write_text(step: str) -> str | None:
    m = _WRITE_PREFIX_RE.match(step.strip())
    if not m:
        return None
    text = m.group(1).strip()
    # Strip surrounding quotes if spoken/typed like 'write "Hello World"'
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        text = text[1:-1]
    return text


def classify_step_intent(step: str) -> str:
    low = step.lower().strip()
    if extract_web_app_prompt(step) is not None:
        return "web_stage_prompt"
    if parse_side_by_side_command(step) is not None:
        return "tile_side_by_side"
    if parse_snap_target_command(step) is not None:
        return "snap_target"
    if low in ("show numbers", "numbers dikhao", "number controls", "label controls", "show controls", "controls dikhao"):
        return "show_numbers"
    if re.match(r"^click\s+#?(\d{1,2})$", low):
        return "click_number"
    if _is_multi_step_goal(step):
        return "workflow"
    if low in ("approve", "approve it", "yes approve", "confirm approval"):
        return "approve_pending"
    if low in ("close popup", "dismiss popup", "close that popup", "close dialog", "dismiss dialog"):
        return "close_popup"
    if low in ("pause", "pause task", "hold on", "wait"):
        return "wf_pause"
    if low in ("continue", "resume", "keep going", "continue task", "resume task"):
        return "wf_resume"
    if low in ("stop", "cancel", "cancel task", "abort", "stop task"):
        return "wf_cancel"
    if low in ("skip", "skip step", "skip this step", "next step"):
        return "wf_skip"
    if any(k in low for k in ("what are you doing", "progress", "task status", "current status")):
        return "wf_status"
    if any(k in low for k in ("emergency stop", "stop everything", "halt desktop", "kill switch")):
        return "estop"
    if any(k in low for k in ("take control", "i'll take over", "my turn", "manual control", "hands off", "pause input")):
        return "takeover"
    if any(k in low for k in ("give control back", "hand back control", "you can continue now", "take over again", "ai control")):
        return "hand_back"
    if any(k in low for k in ("don't click that", "dont click that", "not that button", "use the other option", "wrong option", "undo that action", "stop doing that")):
        return "interrupt_correct"
    if any(k in low for k in ("explain what you're doing", "explain what you are doing", "why are you doing")):
        return "explain_current"
    if any(
        k in low
        for k in (
            "what is currently open",
            "what is this error",
            "what error",
            "why is this application showing an error",
            "explain what is on this screen",
            "explain my screen",
            "describe my screen",
            "what is on my screen",
            "what's on my screen",
        )
    ):
        return "screen_qa"
    if any(k in low for k in ("where is the ", "where can i ", "show me where", "highlight ", "point to ", "circle the ")):
        return "visual_guide"
    if any(k in low for k in ("clear overlays", "clear highlights", "hide overlays")):
        return "clear_overlays"
    if any(k in low for k in ("screenshot", "capture screen", "show screen", "snap screen", "take a shot", "take shot")):
        return "screenshot"
    if any(k in low for k in ("list windows", "open windows", "running apps", "what's open", "whats open", "show windows")):
        return "windows"
    if low in ("hello", "hi", "hey", "good morning", "good afternoon", "good evening", "how are you", "who are you", "what can you do", "help", "thank you", "thanks", "okay", "ok", "nice", "great"):
        return "conversation"
    if any(k in low for k in ("shutdown", "shut down", "restart pc", "reboot", "turn off computer", "turn off pc")):
        return "power_blocked"
    if any(k in low for k in ("lock screen", "lock pc", "lock computer", "lock windows")):
        return "lock_screen"
    if any(k in low for k in ("read screen", "what's on screen", "whats on screen", "list buttons", "read ui", "describe screen")):
        return "inspect_ui"
    if low in ("double click", "double click center"):
        return "double_click"
    if low in ("right click", "right click center"):
        return "right_click"
    if low in ("click center", "left click"):
        return "click_center"
    if low.startswith("click "):
        return "click_ui"
    if _safe_eval_math(step) is not None and any(k in low for k in ("what is", "what's", "calculate", "compute", "solve", "+", "-", "*", "/", "times", "plus", "minus", "divided", "percent")):
        return "math"
    if low.startswith("play ") and "youtube" in low:
        return "url"
    if low in ("clear all", "clear text", "erase all"):
        return "clear_all"
    if low in _SHORTCUT_MAP:
        return "shortcut"
    if re.match(r"^press\s+(?:ctrl|control|alt|shift|win)\s*\+?\s*\w+$", low):
        return "shortcut"
    if any(k in low for k in ("scroll down", "move down", "go down")):
        return "scroll_down"
    if any(k in low for k in ("scroll up", "move up", "go up")):
        return "scroll_up"
    if low.startswith(("focus ", "switch to ", "activate ")):
        return "focus"
    if low.startswith(("minimize ", "maximize ", "restore ", "close ")):
        return "window_action"
    if any(k in low for k in ("volume up", "louder", "increase volume", "turn up")):
        return "volume_up"
    if any(k in low for k in ("volume down", "quieter", "decrease volume", "lower volume", "turn down")):
        return "volume_down"
    if any(k in low for k in ("unmute", "mute")):
        return "mute"
    if any(k in low for k in ("play pause", "pause music", "resume music", "play music")):
        return "play_pause"
    if _extract_write_text(step) is not None:
        t_mode, _ = classify_typing_mode(step)
        return "generate_and_type" if t_mode == "generative" else "type_text"
    if _TELEMETRY_RE.search(low):
        return "telemetry"
    if low.startswith("copy "):
        return "clipboard_set"
    if any(k in low for k in ("read clipboard", "show clipboard", "what's copied")):
        return "clipboard_get"
    if _SETTINGS_RE.search(low):
        return "settings"
    if low.startswith(("go to ", "browse ", "search google for ", "google ", "search web for ", "youtube ")):
        return "url"
    if low.startswith(("ask rag ", "search docs ", "search knowledge ", "rag ", "find in my docs ", "what do my docs say")):
        return "rag"
    if low.startswith(("open ", "launch ", "start ", "run ")):
        return "launch"
    if _is_ambiguous_fragment(step):
        return "ignored_fragment"
    # Only route unrecognized text to full CSV/document workflow if it contains actionable multi-step cues
    if len(low.split()) <= 3:
        return "ignored_fragment"
    return "workflow"


class AgenticSkydiveCoordinator:
    """Continuous multi-task agentic engine with session memory & mid-execution instruction injection."""

    def __init__(
        self,
        *,
        broker: MessageBrokerPort,
        desktop: DesktopAutomationService,
        rag: RagService,
        orchestrator: OrchestratorService,
        memory: MemoryService,
        audit: AuditService,
        llm: LLMProviderPort | None = None,
    ) -> None:
        self._broker = broker
        self._desktop = desktop
        self._rag = rag
        self._orchestrator = orchestrator
        self._memory = memory
        self._audit = audit
        self._llm = llm
        self._sessions: dict[str, ContinuousSessionState] = {}

    async def generate_content(self, prompt: str) -> tuple[str, str]:
        """Generate ready-to-paste text/code via configured LLM, or clearly labelled template fallback."""
        if self._llm is not None and getattr(self._llm, "is_configured", False):
            try:
                sys_prompt = (
                    "You are Orchestra AI Assistant. Produce clean, complete, accurate, ready-to-paste "
                    "plain text or source code (NO markdown triple-backtick fences, NO conversational preamble "
                    "or extra explanation unless asked) tailored directly to the user's request."
                )
                resp = await self._llm.complete(sys_prompt, prompt)
                content = str((resp.get("content") if isinstance(resp, dict) else getattr(resp, "content", "")) or "").strip()
                # Strip accidental markdown code fences so clean code pastes straight into Notepad/editors
                if content.startswith("```"):
                    content = re.sub(r"^```[a-zA-Z0-9\+\#]*\s*\n?", "", content)
                    content = re.sub(r"\n?```\s*$", "", content).strip()
                if content:
                    prov = (resp.get("provider") if isinstance(resp, dict) else None) or getattr(self._llm, "provider_name", "configured")
                    mdl = (resp.get("model") if isinstance(resp, dict) else None) or ""
                    return content, f"llm:{prov}" + (f":{mdl}" if mdl else "")
            except Exception as exc:
                # Surface the honest API error cleanly rather than silently swallowing it
                fallback = _generate_structured_template(prompt)
                return fallback, f"llm_error:{exc}"
        return _generate_structured_template(prompt), "document_template_fallback"

    def get_session(self, user_id: str) -> ContinuousSessionState:
        if user_id not in self._sessions:
            self._sessions[user_id] = ContinuousSessionState(user_id=user_id)
        return self._sessions[user_id]

    def get_session_snapshot(self, user_id: str) -> dict[str, Any]:
        st = self.get_session(user_id)
        return {
            "last_active_app": st.last_active_app,
            "last_workflow_id": st.last_workflow_id,
            "is_executing": st.is_executing,
            "injected_queue_size": len(st.injected_queue),
            "injected_queue": list(st.injected_queue),
            "recent_turns": list(st.recent_turns)[-8:],
        }

    def get_diagnostics(self, user_id: str) -> list[dict[str, Any]]:
        return list(self.get_session(user_id).diagnostics)

    def inject_instruction(self, user_id: str, instruction: str) -> dict[str, Any]:
        """Allow the user to inject an additional task right in the middle of continuous execution.
        Coalesces stale scroll/navigation items and lets cancel/stop/estop preempt immediately!
        """
        st = self.get_session(user_id)
        cleaned = _clean_utterance(instruction)
        intent = classify_step_intent(cleaned)
        if intent in ("estop", "wf_cancel"):
            st.cancel_requested = True
            st.injected_queue.clear()
            return {"queued": False, "preempted": True, "instruction": cleaned, "queue_size": 0, "is_executing": st.is_executing}
        # Coalesce stale scroll / navigation items of the exact same intent
        if intent in ("scroll_down", "scroll_up", "focus"):
            st.injected_queue = deque(item for item in st.injected_queue if classify_step_intent(item) != intent)
        st.injected_queue.append(cleaned)
        return {
            "queued": True,
            "instruction": cleaned,
            "queue_size": len(st.injected_queue),
            "is_executing": st.is_executing,
        }

    async def execute(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        user_email: str,
        raw_command: str,
        folder_scope: str | None = None,
        stt_confidence: float | None = None,
    ) -> dict[str, Any]:
        run_id = f"sky_{uuid4().hex[:10]}"
        t_start = time.monotonic()
        ctx = self.get_session(user_id)
        pre_intent = classify_step_intent(_clean_utterance(raw_command))

        # Preempt immediately on cancel / stop / E-STOP without waiting behind the single-flight lock!
        if pre_intent == "estop":
            res = self._desktop.estop.trigger(f"Preemptive E-STOP: {raw_command}", user_email)
            ctx.cancel_requested = True
            ctx.injected_queue.clear()
            diag = {
                "run_id": run_id,
                "raw_stt": raw_command,
                "confidence": stt_confidence,
                "intent": "estop",
                "matched_agent": "security_policy",
                "allowlist_decision": "preempt_estop",
                "llm_source": "none",
                "failure_category": "estop_active",
                "verification": "ENGAGED",
                "duration_ms": int((time.monotonic() - t_start) * 1000),
                "ts": datetime.now(UTC).isoformat(),
            }
            ctx.diagnostics.appendleft(diag)
            return {
                "run_id": run_id, "mode": "estop", "message": "Emergency Stop engaged immediately.", "spoken_reply": "Emergency Stop engaged.",
                "verified": True, "active_app": ctx.last_active_app, "duration_ms": diag["duration_ms"],
                "data": res, "results": [{"mode": "estop", "message": "Emergency Stop engaged.", "data": res}],
                "agent_trace": [{"step": 1, "agent": "security_policy", "action": "preempt_estop", "status": "COMPLETED", "detail": "Preempted active runs", "duration_ms": diag["duration_ms"]}],
                "a2a_messages": [], "failure_category": "estop_active", "generation_source": "none",
                "llm_configured": bool(self._llm and getattr(self._llm, "is_configured", False)), "diagnostics": diag,
            }

        if pre_intent == "wf_cancel" and ctx.is_executing:
            ctx.cancel_requested = True
            ctx.injected_queue.clear()
            msg = "Cancellation signaled — halting queued steps immediately."
            return {
                "run_id": run_id, "mode": "wf_cancel", "message": msg, "spoken_reply": msg,
                "verified": True, "active_app": ctx.last_active_app, "duration_ms": 1,
                "data": {"cancelled": True}, "results": [{"mode": "wf_cancel", "message": msg, "data": {"cancelled": True}}],
                "agent_trace": [{"step": 1, "agent": "orchestrator", "action": "preempt_cancel", "status": "COMPLETED", "detail": msg, "duration_ms": 1}],
                "a2a_messages": [], "failure_category": "none", "generation_source": "none",
                "llm_configured": bool(self._llm and getattr(self._llm, "is_configured", False)),
            }

        # Auto-resume transient mouse-jitter takeover when user explicitly issues a new hands-free command
        if pre_intent not in ("takeover", "estop", "wf_cancel", "ignored_fragment"):
            tk = self._desktop.takeover.status()
            if tk.get("takeover_active") and str(tk.get("reason") or "").startswith("Detected physical mouse movement"):
                self._desktop.takeover.hand_back()

        async with ctx.exec_lock:
            ctx.cancel_requested = False
            ctx.is_executing = True
            return await self._execute_locked(
                session,
                run_id=run_id,
                t_start=t_start,
                ctx=ctx,
                user_id=user_id,
                user_email=user_email,
                raw_command=raw_command,
                folder_scope=folder_scope,
                stt_confidence=stt_confidence,
            )

    async def _execute_locked(
        self,
        session: AsyncSession,
        *,
        run_id: str,
        t_start: float,
        ctx: ContinuousSessionState,
        user_id: str,
        user_email: str,
        raw_command: str,
        folder_scope: str | None = None,
        stt_confidence: float | None = None,
    ) -> dict[str, Any]:

        agent_trace: list[dict[str, Any]] = []
        a2a_log: list[dict[str, Any]] = []

        def _trace(agent: str, action: str, status: str, detail: str, ms: int) -> None:
            agent_trace.append(
                {
                    "step": len(agent_trace) + 1,
                    "agent": agent,
                    "action": action,
                    "status": status,
                    "detail": detail,
                    "duration_ms": ms,
                }
            )

        def _a2a(frm: str, to: str, mtype: str, summary: str) -> None:
            a2a_log.append(
                {
                    "from_agent": frm,
                    "to_agent": to,
                    "message_type": mtype,
                    "summary": summary,
                    "ts": datetime.now(UTC).isoformat(),
                }
            )

        results: list[dict[str, Any]] = []
        spoken_parts: list[str] = []
        typed_checks: list[tuple[str | None, str, bool]] = []
        primary_mode = "unknown"
        primary_data: Any = None
        all_verified = True
        risk = "LOW"
        failure_category = "none"
        generation_source = "none"
        allowlist_decision = "not_required"
        matched_agent = "voice_assistant"
        verification_thumbnail: str | None = None
        llm_configured = bool(self._llm and getattr(self._llm, "is_configured", False))

        try:
            # 1. VOICE ASSISTANT AGENT — parse compound multi-task queue
            t0 = time.monotonic()
            cleaned = _clean_utterance(raw_command)
            queue: deque[str] = deque(split_continuous_steps(cleaned))
            _trace(
                "voice_assistant",
                "decompose_continuous_plan",
                "COMPLETED",
                f"Queued {len(queue)} step(s): " + " → ".join(f"[{classify_step_intent(s)}] {s[:36]}" for s in queue),
                int((time.monotonic() - t0) * 1000),
            )
            _a2a("voice_assistant", "security_policy", "request", f"Authorize {len(queue)} continuous step(s).")

            # 2. SECURITY & POLICY AGENT
            t0 = time.monotonic()
            signals = detect_prompt_injection_signals(raw_command)
            estop_active = self._desktop.estop.is_active()
            intents = [classify_step_intent(s) for s in queue]
            risk = "HIGH" if "estop" in intents else ("MEDIUM" if any(i in ("type_text", "generate_and_type", "window_action") for i in intents) else "LOW")
            _trace(
                "security_policy",
                "evaluate_policy",
                "COMPLETED",
                f"Risk={risk} · injection_signals={len(signals)} · estop={estop_active}",
                int((time.monotonic() - t0) * 1000),
            )
            _a2a("security_policy", "orchestrator", "response", f"Policy evaluated (risk={risk}, estop={estop_active}).")

            # 3. CONTINUOUS MULTI-TASK EXECUTION LOOP (drains planned steps + any mid-run injected steps!)
            step_idx = 0
            while (queue or ctx.injected_queue) and step_idx < 15:
                if ctx.cancel_requested:
                    msg = "Execution cancelled by user."
                    _trace("orchestrator", "cancelled", "WARNING", msg, 0)
                    spoken_parts.append(msg)
                    break
                if not queue and ctx.injected_queue:
                    injected = ctx.injected_queue.popleft()
                    extra_steps = split_continuous_steps(injected)
                    queue.extend(extra_steps)
                    _trace("orchestrator", "absorb_mid_run_instruction", "COMPLETED", f"Added injected instruction: '{injected}'", 0)
                    _a2a("voice_assistant", "orchestrator", "delegation", f"Mid-task injection absorbed: {injected}")

                step_raw = queue.popleft()
                step_idx += 1
                low = step_raw.lower()
                intent = classify_step_intent(step_raw)
                t_step = time.monotonic()

                await self._broker.publish(
                    EventEnvelope(
                        event_type="skydive.step_started",
                        source_service="orchestrator",
                        payload={"run_id": run_id, "step": step_idx, "intent": intent, "command": step_raw},
                    )
                )

                if intent in ("wf_pause", "wf_resume", "wf_cancel", "wf_skip", "wf_status"):
                    latest_wf = (
                        await session.execute(
                            select(WorkflowExecutionRow)
                            .where(WorkflowExecutionRow.user_id == user_id)
                            .order_by(desc(WorkflowExecutionRow.created_at))
                            .limit(1)
                        )
                    ).scalar_one_or_none()
                    if latest_wf is None:
                        msg = "There are no active workflows right now."
                        _trace("orchestrator", intent, "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                        results.append({"mode": intent, "message": msg, "data": None})
                        spoken_parts.append(msg)
                        primary_mode, primary_data = intent, None
                        continue

                    if intent == "wf_status":
                        live = await self._orchestrator.get_live_state(session, latest_wf.id)
                        msg = f"Workflow '{live['title']}' is {live['status']} at {live['progress_pct']}% verified ({live['counts']['completed']}/{live['counts']['total']} steps). Active agent: {live['active_agent']}."
                        _trace("orchestrator", "read_live_status", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                        results.append({"mode": "wf_status", "message": msg, "data": live})
                        spoken_parts.append(msg)
                        primary_mode, primary_data = "wf_status", live
                    elif intent == "wf_pause":
                        if latest_wf.status in (TaskStatus.RUNNING.value, TaskStatus.READY.value):
                            await self._orchestrator._workflows.transition_workflow(session, latest_wf.id, TaskStatus.PAUSED, actor=user_id, reason="Voice 'pause' command")
                        msg = f"Paused workflow '{latest_wf.id[:8]}'."
                        _trace("orchestrator", "pause_workflow", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                        results.append({"mode": "wf_pause", "message": msg, "data": {"workflow_id": latest_wf.id, "status": "PAUSED"}})
                        spoken_parts.append(msg)
                        primary_mode, primary_data = "wf_pause", {"workflow_id": latest_wf.id}
                    elif intent == "wf_resume":
                        wf_res = await self._orchestrator.run_until_wait_or_done(session, latest_wf.id)
                        live = await self._orchestrator.get_live_state(session, wf_res.id)
                        msg = f"Resumed workflow — now {wf_res.status} ({live['progress_pct']}% verified)."
                        _trace("orchestrator", "resume_workflow", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                        results.append({"mode": "wf_resume", "message": msg, "data": live})
                        spoken_parts.append(msg)
                        primary_mode, primary_data = "wf_resume", live
                    elif intent == "wf_cancel":
                        if latest_wf.status not in (TaskStatus.COMPLETED.value, TaskStatus.FAILED.value, TaskStatus.CANCELLED.value):
                            await self._orchestrator._workflows.transition_workflow(session, latest_wf.id, TaskStatus.CANCELLED, actor=user_id, reason="Voice 'stop' command")
                        msg = "Stopped the current workflow."
                        _trace("orchestrator", "cancel_workflow", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                        results.append({"mode": "wf_cancel", "message": msg, "data": {"workflow_id": latest_wf.id, "status": "CANCELLED"}})
                        spoken_parts.append(msg)
                        primary_mode, primary_data = "wf_cancel", {"workflow_id": latest_wf.id}
                    elif intent == "wf_skip":
                        sk = await self._orchestrator.skip_next_subtask(session, latest_wf.id)
                        msg = f"Skipped step '{sk.get('title', '')}'." if sk["skipped"] else sk["message"]
                        _trace("orchestrator", "skip_subtask", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                        results.append({"mode": "wf_skip", "message": msg, "data": sk})
                        spoken_parts.append(msg)
                        primary_mode, primary_data = "wf_skip", sk

                elif intent == "tile_side_by_side":
                    pair = parse_side_by_side_command(step_raw)
                    if pair is not None:
                        matched_agent = "desktop"
                        res_tile = await self._desktop.tile_side_by_side(session, user_id=user_id, app_left=pair[0], app_right=pair[1])
                        msg = (
                            f"Tiled {pair[0].title()} (left) and {pair[1].title()} (right) side by side."
                            if res_tile.get("both_ok")
                            else f"Tiled available windows ({pair[0]}={res_tile['left'].get('ok')}, {pair[1]}={res_tile['right'].get('ok')})."
                        )
                        _trace("desktop", "tile_side_by_side", "COMPLETED" if res_tile.get("ok") else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                        all_verified = all_verified and bool(res_tile.get("ok"))
                        results.append({"mode": "tile_side_by_side", "message": msg, "data": res_tile})
                        spoken_parts.append(msg)
                        primary_mode, primary_data = "tile_side_by_side", res_tile

                elif intent == "snap_target":
                    sn = parse_snap_target_command(step_raw)
                    if sn is not None:
                        matched_agent = "desktop"
                        res_snap = await self._desktop.snap_window_half(session, user_id=user_id, app_hint=sn[0], side=sn[1])
                        msg = f"Snapped {res_snap.get('window_title', sn[0])} to the {sn[1]} half." if res_snap.get("ok") else f"Could not snap {sn[0]}: {res_snap.get('error')}"
                        _trace("desktop", "snap_window_half", "COMPLETED" if res_snap.get("ok") else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                        all_verified = all_verified and bool(res_snap.get("ok"))
                        results.append({"mode": "snap_target", "message": msg, "data": res_snap})
                        spoken_parts.append(msg)
                        primary_mode, primary_data = "snap_target", res_snap

                elif intent == "show_numbers":
                    matched_agent = "desktop_vision"
                    grid = self._desktop.show_control_numbers(target_app_hint=ctx.last_active_app)
                    msg = f"Labeled {grid['count']} control(s) on '{grid['window_title'] or 'desktop'}'. Say 'click <number>' to act."
                    _trace("desktop_vision", "show_control_numbers", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                    results.append({"mode": "show_numbers", "message": msg, "data": grid})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "show_numbers", grid

                elif intent == "click_number":
                    num_m = re.match(r"^click\s+#?(\d{1,2})$", low)
                    num_val = int(num_m.group(1)) if num_m else 1
                    matched_agent = "desktop"
                    row = await self._desktop.click_numbered_control(session, user_id=user_id, number=num_val)
                    msg = f"Clicked {row.target_element}." if row.verified else f"{row.error_message}"
                    _trace("desktop", "click_numbered_control", "COMPLETED" if row.verified else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                    all_verified = all_verified and row.verified
                    results.append({"mode": "click_number", "message": msg, "data": {"verified": row.verified, "target": row.target_element}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "click_number", {"verified": row.verified, "target": row.target_element}

                elif intent == "ignored_fragment":
                    failure_category = "ambiguous_fragment"
                    allowlist_decision = "skipped_fragment"
                    matched_agent = "voice_assistant"
                    msg = f"Ignored ambiguous speech fragment ('{step_raw}'). Please state a clear Windows or workflow command."
                    _trace("voice_assistant", "reject_fragment", "WARNING", msg, int((time.monotonic() - t_step) * 1000))
                    results.append({"mode": "ignored_fragment", "message": msg, "data": {"raw": step_raw}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "ignored_fragment", {"raw": step_raw}
                    all_verified = False

                elif intent == "web_stage_prompt":
                    parsed_web = extract_web_app_prompt(step_raw)
                    if parsed_web is not None:
                        app_lbl, web_url, web_instr = parsed_web
                        matched_agent = "browser"
                        allowlist_decision = f"browser_url:{web_url}"
                        url_row = await self._desktop.open_url_safe(session, user_id=user_id, url=web_url)
                        drafted_text, generation_source = await self.generate_content(web_instr)
                        await self._desktop.clipboard_set(session, user_id=user_id, text=drafted_text)
                        ctx.last_active_app = "chrome"
                        self._desktop.set_preview_target_hint("chrome")
                        _trace("browser", "open_web_app", "COMPLETED" if url_row.verified else "FAILED", f"Opened {web_url}", int((time.monotonic() - t_step) * 1000))
                        _trace("document", "stage_draft_clipboard", "COMPLETED", f"Staged {len(drafted_text)} chars ({generation_source}) to clipboard — ready to paste (Ctrl+V).", 1)
                        src_label = f"AI ({generation_source})" if generation_source.startswith("llm:") else "Template fallback (no LLM key configured)"
                        msg = f"Opened {app_lbl.title()} ({web_url}) in your browser and staged a {len(drafted_text)}-character draft on your clipboard ({src_label}). Press Ctrl+V inside the page to submit."
                        all_verified = all_verified and url_row.verified
                        results.append({
                            "mode": "web_stage_prompt",
                            "message": msg,
                            "data": {"url": web_url, "app": app_lbl, "staged_chars": len(drafted_text), "source": generation_source, "draft_preview": drafted_text[:300]},
                        })
                        spoken_parts.append(f"Opened {app_lbl.title()} and copied the draft to your clipboard.")
                        primary_mode, primary_data = "web_stage_prompt", {"url": web_url, "staged_chars": len(drafted_text), "source": generation_source}

                elif intent == "close_popup":
                    matched_agent = "desktop"
                    row = await self._desktop.send_shortcut(session, user_id=user_id, key="escape", label="Dismiss Popup (Esc)")
                    msg = "Pressed Escape to dismiss the active popup." if row.verified else f"Could not dismiss popup: {row.error_message}"
                    _trace("desktop", "close_popup", "COMPLETED" if row.verified else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                    results.append({"mode": "shortcut", "message": msg, "data": {"verified": row.verified}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "shortcut", {"verified": row.verified}

                elif intent == "approve_pending":
                    from packages.contracts.enums import ApprovalDecisionType
                    from packages.core.db_models import ApprovalRequestRow
                    pending_req = (
                        await session.execute(
                            select(ApprovalRequestRow)
                            .where(ApprovalRequestRow.user_id == user_id, ApprovalRequestRow.status == "PENDING")
                            .order_by(desc(ApprovalRequestRow.created_at))
                            .limit(1)
                        )
                    ).scalar_one_or_none()
                    if pending_req is None:
                        msg = "There are no pending approvals right now."
                        results.append({"mode": "approve_pending", "message": msg, "data": {"approved": False}})
                    else:
                        await self._orchestrator.resume_after_approval(
                            session, approval_id=pending_req.id, decided_by=user_id, decision=ApprovalDecisionType.APPROVED, comment="Voice 'approve' confirmation"
                        )
                        msg = f"Approved pending {pending_req.risk_level}-risk action '{pending_req.action_type}'."
                        results.append({"mode": "approve_pending", "message": msg, "data": {"approved": True, "approval_id": pending_req.id}})
                    _trace("security_policy", "voice_approve", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "approve_pending", {"message": msg}

                elif intent == "estop":
                    res = self._desktop.estop.trigger(f"Voice/Skydive command: {raw_command}", user_email)
                    msg = "Emergency Stop engaged. All Windows automation is halted."
                    _trace("security_policy", "trigger_estop", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                    results.append({"mode": "estop", "message": msg, "data": res})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "estop", res
                    break

                elif intent == "takeover":
                    tk = self._desktop.takeover.engage_manual(f"Voice command: {raw_command}")
                    msg = "Paused AI mouse and keyboard input. You have full manual control — say 'give control back' when ready."
                    _trace("desktop", "user_takeover", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                    _a2a("desktop", "orchestrator", "escalation", "User took manual control; conflicting AI input suspended.")
                    results.append({"mode": "takeover", "message": msg, "data": tk})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "takeover", tk
                    break

                elif intent == "hand_back":
                    tk = self._desktop.takeover.hand_back()
                    sctx = self._desktop.get_screen_context()
                    msg = f"Control handed back. Re-observed current screen: active window is '{sctx['foreground_window'] or 'desktop'}' ({sctx['window_count']} open windows)."
                    _trace("desktop_vision", "reobserve_after_handback", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                    _a2a("desktop_vision", "orchestrator", "response", f"Fresh screen state captured ({sctx['window_count']} windows).")
                    results.append({"mode": "hand_back", "message": msg, "data": {"takeover": tk, "screen_context": sctx}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "hand_back", {"takeover": tk, "screen_context": sctx}

                elif intent == "interrupt_correct":
                    self._desktop.overlays.clear()
                    sctx = self._desktop.get_screen_context()
                    msg = f"Stopped previous action and re-observed '{sctx['foreground_window'] or 'desktop'}'. Tell me the corrected option to proceed."
                    _trace("orchestrator", "interrupt_and_replan", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                    _a2a("voice_assistant", "planner", "request", f"User corrected mid-task: {step_raw}")
                    results.append({"mode": "interrupt", "message": msg, "data": {"screen_context": sctx, "correction": step_raw}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "interrupt", {"screen_context": sctx, "correction": step_raw}
                    queue.clear()
                    break

                elif intent == "explain_current":
                    last_turn = ctx.recent_turns[-1] if ctx.recent_turns else None
                    sctx = self._desktop.get_screen_context()
                    msg = (
                        f"Active window is '{sctx['foreground_window'] or 'desktop'}'. "
                        f"Last active app: {ctx.last_active_app or 'none'}. "
                        f"Takeover active: {sctx['takeover']['takeover_active']}. "
                        + (f"Previous step was: {last_turn['command']}." if last_turn else "Waiting for your next instruction.")
                    )
                    _trace("orchestrator", "explain_state", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                    results.append({"mode": "explain", "message": msg, "data": sctx})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "explain", sctx

                elif intent == "screen_qa":
                    sctx = self._desktop.get_screen_context()
                    fg = sctx["foreground_window"] or "desktop"
                    errs = sctx["error_indicators"]
                    loads = sctx["loading_indicators"]
                    named = sctx["named_controls"][:8]
                    parts_qa = [f"Currently open foreground window: '{fg}' ({sctx['window_count']} visible window(s))."]
                    if errs:
                        parts_qa.append(f"Visible error cues detected: {'; '.join(errs[:3])}.")
                    elif "error" in low:
                        parts_qa.append("No Win32 error dialog text is currently visible in window titles or accessible controls.")
                    if loads:
                        parts_qa.append(f"Loading cues: {'; '.join(loads[:2])}.")
                    if named:
                        parts_qa.append(f"Visible controls: {', '.join(named)}.")
                    if not sctx["interactive_desktop"]:
                        parts_qa.append("Note: Backend is inside an isolated desktop session; launch START-ORCHESTRA.bat to inspect your real screen.")
                    msg = " ".join(parts_qa)
                    _trace("desktop_vision", "screen_qa", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                    _a2a("desktop_vision", "voice_assistant", "response", f"Grounded screen QA for '{fg}' ({len(errs)} errors).")
                    results.append({"mode": "screen_qa", "message": msg, "data": sctx})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "screen_qa", sctx

                elif intent == "visual_guide":
                    target_lbl = re.sub(
                        r"^(?:where\s+is\s+(?:the\s+)?|where\s+can\s+i\s+(?:find|change|click)\s+(?:the\s+)?|show\s+me\s+where\s+(?:to\s+)?|highlight\s+(?:the\s+)?|point\s+to\s+(?:the\s+)?|circle\s+(?:the\s+)?)",
                        "",
                        step_raw,
                        flags=re.IGNORECASE,
                    ).strip().rstrip("?.!").removesuffix(" button").removesuffix(" setting").strip()
                    guide = self._desktop.highlight_control(
                        target_lbl,
                        target_app_hint=ctx.last_active_app,
                        instruction=f"Look here: {target_lbl}",
                    )
                    if guide["found"]:
                        msg = f"Highlighted '{guide['control']['text']}' in '{guide['window_title']}' with a visual overlay."
                        _trace("desktop_vision", "visual_guide_overlay", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                    else:
                        msg = guide["message"]
                        _trace("desktop_vision", "visual_guide_overlay", "WARNING", msg, int((time.monotonic() - t_step) * 1000))
                    results.append({"mode": "visual_guide", "message": msg, "data": guide})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "visual_guide", guide

                elif intent == "clear_overlays":
                    cnt = self._desktop.overlays.clear()
                    msg = f"Cleared {cnt} visual overlay annotation(s)."
                    _trace("desktop_vision", "clear_overlays", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                    results.append({"mode": "overlays_cleared", "message": msg, "data": {"cleared": cnt}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "overlays_cleared", {"cleared": cnt}

                elif intent == "conversation":
                    if "what can you do" in low or low == "help":
                        msg = "I can control Windows hands-free: open any app or website, open folders like Downloads or Desktop, write and edit text, press shortcuts like Save or Select All, scroll, read or click buttons on screen, take screenshots, calculate math, search your RAG docs, and run full CSV to Excel and Word workflows."
                    elif any(k in low for k in ("thank", "thanks")):
                        msg = "You're welcome! I'm still listening whenever you need the next command."
                    elif "how are you" in low:
                        msg = "All 15 agents are online and listening continuously. What should I do next?"
                    elif "who are you" in low:
                        msg = "I am Orchestra AI, your continuous multi-agent Windows voice assistant."
                    else:
                        msg = "Hi! I'm listening continuously. Tell me any Windows task or app to control."
                    _trace("voice_assistant", "respond_naturally", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                    results.append({"mode": "conversation", "message": msg, "data": {}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "conversation", {}

                elif intent == "power_blocked":
                    msg = "Shutting down or restarting Windows is classified HIGH risk and requires manual confirmation."
                    _trace("security_policy", "block_power_action", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                    results.append({"mode": "policy_blocked", "message": msg, "data": {"risk": "HIGH"}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "policy_blocked", {"risk": "HIGH"}

                elif intent == "lock_screen":
                    row = await self._desktop.lock_workstation(session, user_id=user_id)
                    msg = "Locked your Windows workstation." if row.verified else f"Could not lock screen: {row.error_message}"
                    _trace("desktop", "lock_workstation", "COMPLETED" if row.verified else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                    all_verified = all_verified and row.verified
                    results.append({"mode": "lock", "message": msg, "data": {"verified": row.verified}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "lock", {"verified": row.verified}

                elif intent == "inspect_ui":
                    ui = await self._desktop.inspect_active_ui(session, user_id=user_id, target_app_hint=ctx.last_active_app)
                    names = ui["named_controls"]
                    if names:
                        msg = f"Active window is {ui['window_title']}. Visible controls include: {', '.join(names[:6])}."
                    else:
                        msg = f"Active window is {ui['window_title'] or 'desktop'} with {ui['control_count']} child controls."
                    _trace("desktop", "inspect_ui", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                    results.append({"mode": "inspect_ui", "message": msg, "data": ui})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "inspect_ui", ui

                elif intent == "click_ui":
                    label_q = step_raw.split(" ", 1)[1].strip().removeprefix("on ").removeprefix("the ").removesuffix(" button").strip()
                    row = await self._desktop.click_ui_element(session, user_id=user_id, label_query=label_q, target_app_hint=ctx.last_active_app)
                    msg = f"Clicked {row.target_element}." if row.verified else f"{row.error_message}"
                    _trace("desktop", "click_ui", "COMPLETED" if row.verified else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                    all_verified = all_verified and row.verified
                    results.append({"mode": "click_ui", "message": msg, "data": {"verified": row.verified, "target": row.target_element}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "click_ui", {"verified": row.verified, "target": row.target_element}

                elif intent in ("click_center", "double_click", "right_click"):
                    btn = "right" if intent == "right_click" else "left"
                    dbl = intent == "double_click"
                    row = await self._desktop.pointer_click(session, user_id=user_id, button=btn, double=dbl)
                    msg = f"Performed {intent.replace('_', ' ')}." if row.verified else f"Click failed: {row.error_message}"
                    _trace("desktop", intent, "COMPLETED" if row.verified else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                    all_verified = all_verified and row.verified
                    results.append({"mode": "mouse", "message": msg, "data": {"verified": row.verified}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "mouse", {"verified": row.verified}

                elif intent == "math":
                    ans = _safe_eval_math(step_raw)
                    val_str = str(int(ans)) if ans is not None and ans.is_integer() else str(ans)
                    msg = f"The answer is {val_str}."
                    _trace("orchestrator", "compute_math", "COMPLETED", f"{step_raw} = {val_str}", int((time.monotonic() - t_step) * 1000))
                    results.append({"mode": "math", "message": msg, "data": {"expression": step_raw, "result": ans}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "math", {"expression": step_raw, "result": ans}

                elif intent == "launch":
                    target = step_raw.split(" ", 1)[1].strip()
                    target = target.removeprefix("the ").removeprefix("my ").removeprefix("app ").strip().rstrip(".,!?;:")
                    t_low = target.lower()
                    # 3b. Extract clean app target; route unknown web sentences safely rather than failing .exe allowlist
                    target_words = t_low.split()
                    if len(target_words) >= 4 and any(w in target_words for w in ("ask", "write", "tell", "send", "create", "draft")):
                        matched_agent = "voice_assistant"
                        allowlist_decision = "rejected_compound_sentence"
                        failure_category = "ambiguous_fragment"
                        msg = f"Could not separate target app from instructions in '{step_raw}'. Try 'open chatgpt and ask it to ...' or 'open notepad and write ...'."
                        _trace("voice_assistant", "parse_guard", "WARNING", msg, int((time.monotonic() - t_step) * 1000))
                        results.append({"mode": "clarification_needed", "message": msg, "data": {"raw": step_raw}})
                        spoken_parts.append(msg)
                        primary_mode, primary_data = "clarification_needed", {"raw": step_raw}
                        all_verified = False
                        continue
                    elif t_low in _WEB_SITE_MAP:
                        row = await self._desktop.open_url_safe(session, user_id=user_id, url=_WEB_SITE_MAP[t_low])
                        ctx.last_active_app = "chrome"
                        msg = f"Opened {target.title()} in your browser."
                        _trace("desktop", "open_website", "COMPLETED" if row.verified else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                        all_verified = all_verified and row.verified
                        results.append({"mode": "url", "message": msg, "data": {"verified": row.verified, "url": row.target_element}})
                        spoken_parts.append(msg)
                        primary_mode, primary_data = "url", {"verified": row.verified, "url": row.target_element}
                    elif t_low in _KNOWN_FOLDER_KEYS:
                        row = await self._desktop.open_known_folder(session, user_id=user_id, folder_key=t_low)
                        ctx.last_active_app = "explorer"
                        msg = f"Opened your {target.title()} folder." if row.verified else f"Could not open {target}: {row.error_message}"
                        _trace("desktop", "open_known_folder", "COMPLETED" if row.verified else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                        all_verified = all_verified and row.verified
                        results.append({"mode": "launch", "message": msg, "data": {"verified": row.verified, "app": "explorer.exe"}})
                        spoken_parts.append(msg)
                        primary_mode, primary_data = "launch", {"verified": row.verified, "app": "explorer.exe"}
                    elif target.startswith(("http://", "https://")) or (any(d in t_low for d in (".com", ".org", ".edu", ".dev", ".io")) and " " not in target):
                        row = await self._desktop.open_url_safe(session, user_id=user_id, url=target)
                        msg = f"Opened {row.target_element} in your browser."
                        _trace("desktop", "open_url", "COMPLETED" if row.verified else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                        all_verified = all_verified and row.verified
                        results.append({"mode": "url", "message": msg, "data": {"verified": row.verified, "url": row.target_element}})
                        spoken_parts.append(msg)
                        primary_mode, primary_data = "url", {"verified": row.verified, "url": row.target_element}
                    elif "folder" in target.lower() and folder_scope:
                        row = await self._desktop.launch_explorer_folder(session, user_id=user_id, folder_path=folder_scope)
                        ctx.last_active_app = "explorer"
                        msg = "Opened your authorized project folder in File Explorer." if row.verified else f"Could not open folder: {row.error_message}"
                        _trace("desktop", "launch_explorer", "COMPLETED" if row.verified else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                        all_verified = all_verified and row.verified
                        results.append({"mode": "launch", "message": msg, "data": {"verified": row.verified, "app": "explorer.exe"}})
                        spoken_parts.append(msg)
                        primary_mode, primary_data = "launch", {"verified": row.verified, "app": "explorer.exe"}
                    else:
                        row = await self._desktop.launch_app(session, user_id=user_id, executable=target)
                        if row.verified:
                            ctx.last_active_app = target
                            ctx.has_typed_in_active_app = False
                            self._desktop.set_preview_target_hint(target)
                            msg = f"Opened {target.title()}."
                        else:
                            msg = f"Could not open {target}: {row.error_message}"
                        _trace("desktop", "launch_app", "COMPLETED" if row.verified else "FAILED", f"{row.target_app} ({row.status})", int((time.monotonic() - t_step) * 1000))
                        all_verified = all_verified and row.verified
                        results.append({"mode": "launch", "message": msg, "data": {"verified": row.verified, "app": row.target_app, "error": row.error_message}})
                        spoken_parts.append(msg)
                        primary_mode, primary_data = "launch", {"verified": row.verified, "app": row.target_app}

                elif intent == "generate_and_type":
                    _, gen_prompt = classify_typing_mode(step_raw)
                    t_gen = time.monotonic()
                    generated_text, generation_source = await self.generate_content(gen_prompt)
                    if not generation_source.startswith("llm:"):
                        failure_category = "llm_unconfigured" if failure_category == "none" else failure_category
                    matched_agent = "document"
                    _trace(
                        "document",
                        "generate_content",
                        "COMPLETED",
                        f"Generated {len(generated_text)} chars ({generation_source}) for '{gen_prompt[:48]}'",
                        max(1, int((time.monotonic() - t_gen) * 1000)),
                    )
                    _a2a("document", "desktop", "delegation", f"Typing generated content ({len(generated_text)} chars, {generation_source}).")

                    # Ensure a target editor is available when user didn't explicitly launch one first
                    t_type = time.monotonic()
                    row = await self._desktop.type_text_into_active_window(
                        session,
                        user_id=user_id,
                        text=generated_text,
                        target_app_hint=ctx.last_active_app,
                        new_line_first=ctx.has_typed_in_active_app,
                    )
                    if row.verified:
                        ctx.has_typed_in_active_app = True
                        if generation_source.startswith("llm:"):
                            src_note = f"AI model ({generation_source.removeprefix('llm:')})"
                        elif generation_source.startswith("llm_error:"):
                            src_note = f"template fallback (API error: {generation_source.removeprefix('llm_error:')[:100]})"
                        else:
                            src_note = "structured template (no LLM key configured)"
                        msg = f"Generated {len(generated_text)} chars via {src_note} and typed into {ctx.last_active_app or row.target_app}."
                    else:
                        failure_category = "verification_failed"
                        msg = f"Generated {len(generated_text)} chars, but typing into {ctx.last_active_app or row.target_app} failed verification: {row.error_message}"
                    typed_checks.append((ctx.last_active_app, generated_text, row.verified))
                    _trace(
                        "desktop",
                        "type_text",
                        "COMPLETED" if row.verified else "FAILED",
                        f"{len(generated_text)} generated chars -> {row.target_app} ({row.status})",
                        int((time.monotonic() - t_type) * 1000),
                    )
                    all_verified = all_verified and row.verified
                    results.append(
                        {
                            "mode": "generated_type",
                            "message": msg,
                            "data": {
                                "verified": row.verified,
                                "app": row.target_app,
                                "source": generation_source,
                                "char_count": len(generated_text),
                                "generated_text": generated_text,
                                "error": row.error_message,
                            },
                        }
                    )
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "generated_type", {
                        "verified": row.verified,
                        "app": row.target_app,
                        "source": generation_source,
                        "char_count": len(generated_text),
                    }

                elif intent == "type_text":
                    txt = _extract_write_text(step_raw) or step_raw
                    # Focus the remembered active app (e.g., Notepad just opened in step 1 OR previous turn!)
                    row = await self._desktop.type_text_into_active_window(
                        session,
                        user_id=user_id,
                        text=txt,
                        target_app_hint=ctx.last_active_app,
                        new_line_first=ctx.has_typed_in_active_app,
                    )
                    if row.verified:
                        ctx.has_typed_in_active_app = True
                        msg = f"Wrote '{txt[:60]}' in {ctx.last_active_app or row.target_app}."
                    else:
                        failure_category = "verification_failed"
                        msg = f"Could not type text: {row.error_message}"
                    typed_checks.append((ctx.last_active_app, txt, row.verified))
                    _trace("desktop", "type_text", "COMPLETED" if row.verified else "FAILED", f"{len(txt)} chars -> {row.target_app} ({row.status})", int((time.monotonic() - t_step) * 1000))
                    all_verified = all_verified and row.verified
                    results.append({"mode": "type", "message": msg, "data": {"verified": row.verified, "app": row.target_app, "text": txt, "error": row.error_message}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "type", {"verified": row.verified, "app": row.target_app}

                elif intent == "screenshot":
                    row = await self._desktop.capture_screenshot(session, user_id=user_id)
                    data = {
                        "id": row.id,
                        "verified": row.verified,
                        "file_name": row.post_state_json.get("file_name"),
                        "url": f"/api/v1/desktop/screenshots/{row.post_state_json.get('file_name')}" if row.verified else None,
                        "size_bytes": row.post_state_json.get("size_bytes", 0),
                    }
                    if row.verified and data["url"]:
                        verification_thumbnail = data["url"]
                    msg = "Captured your live Windows screen." if row.verified else f"Screenshot failed: {row.error_message}"
                    _trace("desktop", "capture_screenshot", "COMPLETED" if row.verified else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                    all_verified = all_verified and row.verified
                    results.append({"mode": "screenshot", "message": msg, "data": data})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "screenshot", data

                elif intent == "windows":
                    win = self._desktop.list_windows()
                    msg = f"You have {win['count']} visible Windows windows open."
                    _trace("desktop", "list_windows", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                    results.append({"mode": "windows", "message": msg, "data": win})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "windows", win

                elif intent == "focus":
                    q = step_raw.split(" ", 2)[-1] if low.startswith("switch to ") else step_raw.split(" ", 1)[1]
                    row = await self._desktop.focus_window(session, user_id=user_id, title_query=q)
                    if row.verified:
                        ctx.last_active_app = q
                    msg = f"Focused {row.target_element}." if row.verified else f"Could not focus '{q}'."
                    _trace("desktop", "focus_window", "COMPLETED" if row.verified else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                    all_verified = all_verified and row.verified
                    results.append({"mode": "focus", "message": msg, "data": {"verified": row.verified, "title": row.target_element}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "focus", {"verified": row.verified, "title": row.target_element}

                elif intent == "clear_all":
                    await self._desktop.send_shortcut(session, user_id=user_id, key="a", ctrl=True, target_app_hint=ctx.last_active_app, label="Select All")
                    row = await self._desktop.send_shortcut(session, user_id=user_id, key="backspace", target_app_hint=ctx.last_active_app, label="Clear All")
                    ctx.has_typed_in_active_app = False
                    msg = f"Cleared text in {ctx.last_active_app or row.target_app}." if row.verified else f"Could not clear: {row.error_message}"
                    _trace("desktop", "clear_all", "COMPLETED" if row.verified else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                    all_verified = all_verified and row.verified
                    results.append({"mode": "shortcut", "message": msg, "data": {"verified": row.verified}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "shortcut", {"verified": row.verified}

                elif intent == "shortcut":
                    if low in _SHORTCUT_MAP:
                        k_name, mods, desc_lbl = _SHORTCUT_MAP[low]
                    else:
                        ctrl_m = bool(re.search(r"\b(?:ctrl|control)\b", low))
                        alt_m = bool(re.search(r"\balt\b", low))
                        shift_m = bool(re.search(r"\bshift\b", low))
                        win_m = bool(re.search(r"\bwin\b", low))
                        k_name = re.sub(r"\s+", "", re.sub(r"^(?:press\s+)|\b(?:ctrl|control|alt|shift|win|\+)\b", "", low))
                        mods = {"ctrl": ctrl_m, "alt": alt_m, "shift": shift_m, "win": win_m}
                        desc_lbl = step_raw
                    row = await self._desktop.send_shortcut(
                        session,
                        user_id=user_id,
                        key=k_name,
                        ctrl=mods.get("ctrl", False),
                        alt=mods.get("alt", False),
                        shift=mods.get("shift", False),
                        win=mods.get("win", False),
                        target_app_hint=ctx.last_active_app,
                        label=desc_lbl,
                    )
                    msg = f"Executed {desc_lbl}." if row.verified else f"Could not press {desc_lbl}: {row.error_message}"
                    _trace("desktop", "shortcut", "COMPLETED" if row.verified else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                    all_verified = all_verified and row.verified
                    results.append({"mode": "shortcut", "message": msg, "data": {"verified": row.verified, "label": desc_lbl}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "shortcut", {"verified": row.verified, "label": desc_lbl}

                elif intent in ("scroll_down", "scroll_up"):
                    direction = "up" if intent == "scroll_up" else "down"
                    row = await self._desktop.scroll_window(session, user_id=user_id, direction=direction, amount=6, target_app_hint=ctx.last_active_app)
                    msg = f"Scrolled {direction}." if row.verified else f"Could not scroll: {row.error_message}"
                    _trace("desktop", intent, "COMPLETED" if row.verified else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                    all_verified = all_verified and row.verified
                    results.append({"mode": "scroll", "message": msg, "data": {"verified": row.verified, "direction": direction}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "scroll", {"verified": row.verified, "direction": direction}

                elif intent == "window_action":
                    verb, rest = step_raw.split(" ", 1)
                    row = await self._desktop.window_action(session, user_id=user_id, action=verb.lower(), title_query=rest.strip())
                    if verb.lower() == "close" and row.verified and ctx.last_active_app and ctx.last_active_app.lower() in rest.lower():
                        ctx.last_active_app = None
                        ctx.has_typed_in_active_app = False
                    msg = f"{verb.title()}d {row.target_element}." if row.verified else f"Could not {verb.lower()} '{rest.strip()}'."
                    _trace("desktop", f"window_{verb.lower()}", "COMPLETED" if row.verified else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                    all_verified = all_verified and row.verified
                    results.append({"mode": "window_action", "message": msg, "data": {"verified": row.verified}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "window_action", {"verified": row.verified}

                elif intent in ("volume_up", "volume_down", "mute", "play_pause"):
                    row = await self._desktop.media_control(session, user_id=user_id, action=intent)
                    labels = {"volume_up": "Turned the volume up.", "volume_down": "Turned the volume down.", "mute": "Toggled mute.", "play_pause": "Toggled media playback."}
                    msg = labels[intent]
                    _trace("desktop", f"media_{intent}", "COMPLETED" if row.verified else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                    results.append({"mode": "media", "message": msg, "data": {"action": intent}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "media", {"action": intent}

                elif intent == "telemetry":
                    if "what time" in low or "date today" in low:
                        now_str = datetime.now().strftime("%I:%M %p on %A, %B %d")
                        msg = f"It is {now_str}."
                        data = {"time": now_str}
                    else:
                        tel = get_system_telemetry()
                        msg = f"{tel['hostname']} is using {tel['ram_percent']}% RAM and {tel['disk_percent']}% disk across {tel['cpu_cores']} cores."
                        data = tel
                    _trace("desktop", "read_telemetry", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                    results.append({"mode": "telemetry", "message": msg, "data": data})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "telemetry", data

                elif intent == "clipboard_set":
                    txt = step_raw[5:].strip()
                    row = await self._desktop.clipboard_set(session, user_id=user_id, text=txt)
                    msg = f"Copied {len(txt)} characters to your clipboard."
                    _trace("desktop", "clipboard_write", "COMPLETED" if row.verified else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                    results.append({"mode": "clipboard", "message": msg, "data": {"verified": row.verified}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "clipboard", {"verified": row.verified}

                elif intent == "clipboard_get":
                    clip = await self._desktop.clipboard_get()
                    msg = f"Your clipboard says: {clip[:120]}" if clip else "Your clipboard is empty."
                    _trace("desktop", "clipboard_read", "COMPLETED", f"Read {len(clip)} chars.", int((time.monotonic() - t_step) * 1000))
                    results.append({"mode": "clipboard", "message": msg, "data": {"text": clip}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "clipboard", {"text": clip}

                elif intent == "settings":
                    matched = next(
                        (k for k in ("windows update", "display", "sound", "wifi", "wi-fi", "bluetooth", "network", "storage", "battery", "privacy", "apps", "personalization", "notifications", "about", "settings") if k in low),
                        "settings",
                    )
                    row = await self._desktop.open_windows_settings(session, user_id=user_id, page=matched)
                    msg = f"Opened Windows {matched.title()} settings."
                    _trace("desktop", "open_settings", "COMPLETED" if row.verified else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                    results.append({"mode": "settings", "message": msg, "data": {"uri": row.target_element, "verified": row.verified}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "settings", {"uri": row.target_element}

                elif intent == "url":
                    if "google" in low or "search web" in low:
                        q = step_raw.split("for ", 1)[-1] if "for " in low else step_raw.split(" ", 1)[1]
                        url = f"https://www.google.com/search?q={urllib.parse.quote(q)}"
                        msg = f"Searching Google for {q}."
                    elif low.startswith("play ") and "youtube" in low:
                        q = re.sub(r"\s+on\s+youtube$", "", step_raw[5:].strip(), flags=re.IGNORECASE).strip()
                        url = f"https://www.youtube.com/results?search_query={urllib.parse.quote(q)}"
                        msg = f"Searching YouTube for {q}."
                    elif low.startswith("youtube "):
                        q = step_raw.split(" ", 1)[1]
                        url = f"https://www.youtube.com/results?search_query={urllib.parse.quote(q)}"
                        msg = f"Opening YouTube results for {q}."
                    else:
                        url = step_raw.split(" ", 2)[-1] if low.startswith("go to ") else step_raw.split(" ", 1)[1]
                        msg = f"Opening {url} in your browser."
                    row = await self._desktop.open_url_safe(session, user_id=user_id, url=url)
                    _trace("desktop", "open_url", "COMPLETED" if row.verified else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                    results.append({"mode": "url", "message": msg, "data": {"url": row.target_element, "verified": row.verified}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "url", {"url": row.target_element}

                elif intent == "rag":
                    q = step_raw.split("for ", 1)[-1] if "for " in low else (step_raw[4:] if low.startswith("rag ") else step_raw.split(" ", 2)[-1])
                    rag_res = await self._rag.query(session, user_id=user_id, question=q)
                    msg = f"Found {len(rag_res['citations'])} matching passage(s) in your knowledge base."
                    _trace("rag_knowledge", "semantic_retrieve", "COMPLETED", msg, int((time.monotonic() - t_step) * 1000))
                    _a2a("rag_knowledge", "voice_assistant", "response", f"Returned {len(rag_res['citations'])} cited RAG chunks.")
                    results.append({"mode": "rag", "message": msg, "data": rag_res})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "rag", rag_res

                else:
                    needs_folder = any(k in low for k in ("csv", "folder", "documents", "find the", "excel", "workbook", "word report", "word summary", "output folder", "analyse", "analyze"))
                    # Use the user's connected API key LLM for general AI requests, coding questions, and prompts
                    if not needs_folder and self._llm is not None and getattr(self._llm, "is_configured", False):
                        try:
                            sys_prompt = (
                                "You are Orchestra AI, a helpful Windows desktop assistant. "
                                "Answer clearly and concisely. If the user asks for code, provide clean working code."
                            )
                            resp = await self._llm.complete(sys_prompt, step_raw)
                            content = str((resp.get("content") if isinstance(resp, dict) else getattr(resp, "content", "")) or "").strip()
                            prov = (resp.get("provider") if isinstance(resp, dict) else None) or getattr(self._llm, "provider_name", "llm")
                            mdl = (resp.get("model") if isinstance(resp, dict) else None) or ""
                            generation_source = f"llm:{prov}" + (f":{mdl}" if mdl else "")
                            if content:
                                _trace("voice_assistant", "llm_answer", "COMPLETED", f"Answered via {generation_source}", int((time.monotonic() - t_step) * 1000))
                                results.append({"mode": "ai_answer", "message": content, "data": {"source": generation_source, "provider": prov, "model": mdl}})
                                spoken_parts.append(content)
                                primary_mode, primary_data = "ai_answer", {"source": generation_source, "provider": prov, "model": mdl}
                                await asyncio.sleep(0.01)
                                continue
                        except Exception as exc:
                            err_msg = f"AI model request failed: {exc}"
                            failure_category = "llm_error"
                            _trace("voice_assistant", "llm_answer", "FAILED", err_msg, int((time.monotonic() - t_step) * 1000))
                            results.append({"mode": "error", "message": err_msg, "data": {"error": str(exc)}})
                            spoken_parts.append(err_msg)
                            primary_mode, primary_data = "error", {"error": str(exc)}
                            all_verified = False
                            await asyncio.sleep(0.01)
                            continue

                    if needs_folder and not folder_scope:
                        first_scope = (
                            await session.execute(
                                select(AuthorizedFolderScopeRow).where(
                                    AuthorizedFolderScopeRow.user_id == user_id,
                                    AuthorizedFolderScopeRow.revoked_at.is_(None),
                                ).limit(1)
                            )
                        ).scalar_one_or_none()
                        if first_scope is not None:
                            folder_scope = first_scope.path
                        else:
                            msg = "Which project folder should I analyze? Please authorize a folder first."
                            _trace("voice_assistant", "ask_clarification", "WARNING", msg, int((time.monotonic() - t_step) * 1000))
                            results.append({"mode": "clarification_needed", "message": msg, "data": {"needs": "folder_scope"}})
                            spoken_parts.append(msg)
                            primary_mode, primary_data = "clarification_needed", {"needs": "folder_scope"}
                            all_verified = False
                            continue

                    wf = await self._orchestrator.submit_and_execute(
                        session,
                        user_id=user_id,
                        title=f"Autonomous: {step_raw[:52]}",
                        instruction=step_raw,
                        authorized_folder_scope=folder_scope,
                        open_explorer=False,
                    )
                    ctx.last_workflow_id = wf.id
                    live = await self._orchestrator.get_live_state(session, wf.id)
                    out_dir = live.get("output_folder")
                    if wf.status == "COMPLETED" and out_dir:
                        msg = f"Completed all {live['counts']['verified']} verified steps and saved Excel & Word files in {out_dir}."
                    else:
                        msg = f"Workflow finished with status {wf.status} ({live['progress_pct']}% verified)."
                    _trace("orchestrator", "continuous_dag_loop", "COMPLETED" if wf.status in ("COMPLETED", "WAITING_FOR_APPROVAL") else "FAILED", msg, int((time.monotonic() - t_step) * 1000))
                    results.append({"mode": "workflow", "message": msg, "data": {"workflow_id": wf.id, "status": wf.status, "live": live, "summary": wf.summary_json}})
                    spoken_parts.append(msg)
                    primary_mode, primary_data = "workflow", {"workflow_id": wf.id, "status": wf.status, "live": live, "summary": wf.summary_json}

                # Yield briefly so mid-task injected instructions can interleave cleanly!
                await asyncio.sleep(0.01)

            # 4. VALIDATION AGENT — real independent verification (never 0 ms rubber-stamp PASS!)
            t_val = time.monotonic()
            val_checks: list[str] = []
            for app_hint, expected_txt, type_ok in typed_checks:
                if not type_ok:
                    all_verified = False
                    val_checks.append(f"text_entry_failed({app_hint or 'active'})")
                    continue
                chk = self._desktop.verify_window_contains_text(
                    target_app_hint=app_hint,
                    expected_text=expected_txt,
                )
                if chk.get("matched"):
                    val_checks.append(f"{chk['method']}:{chk['char_count']}ch OK")
                else:
                    all_verified = False
                    val_checks.append(f"FAIL:{chk.get('reason', 'text missing')}")
            val_ms = max(1, int((time.monotonic() - t_val) * 1000))
            val_detail = (
                f"Verified {len(results)} step(s): {'PASS' if all_verified else 'FAIL'}"
                + (f" [{'; '.join(val_checks)}]" if val_checks else ".")
            )
            _trace(
                "validation",
                "verify_outcomes",
                "COMPLETED" if all_verified else "FAILED",
                val_detail,
                val_ms,
            )
            _a2a("validation", "voice_assistant", "validation_result", val_detail)

            spoken_reply = " ".join(spoken_parts).strip() or "Done."
            ctx.recent_turns.append(
                {
                    "run_id": run_id,
                    "command": raw_command,
                    "reply": spoken_reply,
                    "steps": len(results),
                    "active_app": ctx.last_active_app,
                    "ts": datetime.now(UTC).isoformat(),
                }
            )
            await self._memory.upsert(
                session,
                user_id=user_id,
                layer=MemoryLayer.SHORT_TERM,
                namespace="voice_skydive",
                content=f"Command: {cleaned} -> {spoken_reply}",
                source_type="voice_skydive",
                provenance_ref=run_id,
                trust_level=TrustLevel.SYSTEM_OBSERVED,
            )
            await self._audit.record(
                session,
                event_type="agentic.skydive_executed",
                actor_type="agent",
                actor_id="voice_assistant",
                user_id=user_id,
                resource_type="skydive_run",
                resource_id=run_id,
                action=primary_mode,
                outcome=AuditOutcome.SUCCESS if all_verified else AuditOutcome.FAILURE,
                risk_level=RiskLevel(risk),
                details={"command": cleaned, "steps": len(results), "active_app": ctx.last_active_app},
            )
            await self._broker.publish(
                EventEnvelope(
                    event_type=EventType.AGENT_COMPLETED.value,
                    source_service="voice_assistant",
                    payload={"run_id": run_id, "mode": primary_mode, "active_app": ctx.last_active_app, "message": spoken_reply},
                )
            )
            diag_record = {
                "run_id": run_id,
                "raw_stt": raw_command,
                "confidence": stt_confidence,
                "intent": primary_mode,
                "matched_agent": matched_agent,
                "allowlist_decision": allowlist_decision,
                "llm_source": generation_source,
                "failure_category": failure_category,
                "verification": "PASS" if all_verified else "FAIL",
                "duration_ms": int((time.monotonic() - t_start) * 1000),
                "ts": datetime.now(UTC).isoformat(),
            }
            ctx.diagnostics.appendleft(diag_record)
            return {
                "run_id": run_id,
                "mode": primary_mode,
                "message": spoken_reply,
                "spoken_reply": spoken_reply,
                "verified": all_verified,
                "active_app": ctx.last_active_app,
                "duration_ms": diag_record["duration_ms"],
                "data": primary_data,
                "results": results,
                "agent_trace": agent_trace,
                "a2a_messages": a2a_log,
                "failure_category": failure_category,
                "generation_source": generation_source,
                "llm_configured": llm_configured,
                "verification_thumbnail": verification_thumbnail,
                "diagnostics": diag_record,
            }
        finally:
            ctx.is_executing = False
