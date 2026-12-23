"""Jiwa-inspired Multilingual (English / Hindi / Hinglish) Voice Engine,
Side-by-Side Window Tiling & Numbered Control Grid for Windows 10/11.

Ported and adapted from the MIT-licensed Jiwa project:
https://github.com/AryaBandhu/jiwa
Copyright (c) 2026 Aryabandhu and Yashu Developer (Jiwa), MIT License.

Provides:
- Devanagari -> Latin Hinglish transliteration for spoken Hindi STT output
- Hinglish -> canonical English ORCHESTRA command normalization
- Side-by-side & snap left/right window tiling parsers + monitor work-area geometry
- Numbered control grid state (#1, #2, #3...) for hands-free "click 3" interaction
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

# Common Hindi / Hinglish Devanagari words mapped to natural Latin Hinglish (from jiwa/app/hinglish.js)
_DEVANAGARI_WORDS: dict[str, str] = {
    "है": "hai",
    "हैं": "hain",
    "मैं": "main",
    "में": "mein",
    "नहीं": "nahi",
    "नही": "nahi",
    "और": "aur",
    "पर": "par",
    "अब": "ab",
    "कर": "kar",
    "करो": "karo",
    "कर दो": "kar do",
    "खोलो": "kholo",
    "खोल": "khol",
    "बंद": "band",
    "नीचे": "neeche",
    "ऊपर": "upar",
    "बाएं": "left",
    "दाएं": "right",
    "लेफ्ट": "left",
    "राइट": "right",
    "साइड": "side",
    "क्लिक": "click",
    "स्क्रीन": "screen",
    "स्क्रीनशॉट": "screenshot",
    "यूट्यूब": "youtube",
    "सर्च": "search",
    "बटन": "button",
    "ओपन": "open",
    "टाइप": "type",
    "ब्राउज़र": "browser",
    "क्रोम": "chrome",
    "कैलकुलेटर": "calculator",
    "नोटपैड": "notepad",
    "विंडो": "window",
    "गूगल": "google",
    "सेटिंग्स": "settings",
    "फाइल": "file",
    "फ़ाइल": "file",
    "फोल्डर": "folder",
    "पेज": "page",
    "टैब": "tab",
    "रुको": "ruko",
    "दिखाओ": "dikhao",
    "लो": "lo",
    "लगा दो": "laga do",
    "आधा": "aadha",
}

_DEVANAGARI_CHARS: dict[str, str] = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "च": "ch", "छ": "chh",
    "ज": "j", "झ": "jh", "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n", "प": "p",
    "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r",
    "ल": "l", "व": "v", "श": "sh", "ष": "sh", "स": "s", "ह": "h",
    "अ": "a", "आ": "a", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u",
    "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ा": "a", "ि": "i",
    "ी": "i", "ु": "u", "ू": "u", "े": "e", "ै": "ai", "ो": "o",
    "ौ": "au", "ं": "n", "ँ": "n", "्": "",
}

_KNOWN_APP_NAMES = (
    "chrome", "edge", "brave", "firefox", "notepad", "calculator", "calc",
    "explorer", "files", "vscode", "vs code", "word", "excel", "powerpoint",
    "outlook", "settings", "youtube", "gmail", "github", "spotify", "paint",
)


def transliterate_devanagari(text: str) -> str:
    """Convert Devanagari Hindi STT output into readable Latin Hinglish."""
    if not any("\u0900" <= ch <= "\u097f" for ch in text):
        return text
    s = unicodedata.normalize("NFC", text)
    for hindi, latin in sorted(_DEVANAGARI_WORDS.items(), key=lambda kv: -len(kv[0])):
        s = s.replace(hindi, f" {latin} ")
    out = []
    for ch in s:
        if ch in _DEVANAGARI_CHARS:
            out.append(_DEVANAGARI_CHARS[ch])
        else:
            out.append(ch)
    return re.sub(r"\s+", " ", "".join(out)).strip()


def normalize_hinglish_command(raw: str) -> str:
    """Normalize Hindi/Hinglish voice utterances into canonical English ORCHESTRA commands.

    Examples:
        "Notepad kholo" -> "open notepad"
        "YouTube kholo aur lofi music search karo" -> "youtube lofi music"
        "Chrome aur Notepad side by side laga do" -> "arrange chrome and notepad side by side"
        "Chrome band karo" -> "close chrome"
        "neeche scroll karo" -> "scroll down"
        "Aadha page neeche scroll karo" -> "scroll down"
        "Screenshot lo" -> "take screenshot"
        "numbers dikhao" -> "show numbers"
        "ruko" -> "stop"
    """
    txt = transliterate_devanagari(raw).strip()
    low = re.sub(r"[.!?।]+$", "", txt.lower()).strip()
    low = re.sub(r"^(?:(?:hey|hi|hello|ok|okay)\s+(?:jiwa|jeeva|jiva)\s*[, ]*)", "", low).strip()
    low = re.sub(r"^(?:(?:ab|phir|bhai|zara)\s+)+", "", low).strip()

    # Exact short Hinglish commands
    if low in ("ruko", "band karo", "bas", "ruk jao"):
        return "stop"
    if low in ("numbers dikhao", "number dikhao", "show numbers", "show controls", "controls dikhao"):
        return "show numbers"
    if low in ("tum kya kar sakte ho", "kya kar sakte ho"):
        return "what can you do"
    if low in ("screenshot lo", "screen shot lo", "photo lo screen ki", "screenshot le lo"):
        return "take screenshot"
    if any(k in low for k in ("neeche scroll", "niche scroll", "neeche karo", "niche karo")):
        return "scroll down"
    if any(k in low for k in ("upar scroll", "oopar scroll", "upar karo", "oopar karo")):
        return "scroll up"

    # Short-circuit already-canonical English commands so normalization is 100% idempotent!
    if re.match(r"^(?:arrange|tile|split)\s+.+\s+side\s*(?:by|-)\s*side$", low):
        return re.sub(r"^(?:arrange|tile|split)\s+(?:(?:arrange|tile|split)\s+)+", "arrange ", low)
    if re.match(r"^(?:snap|move|dock)\s+.+\s+(?:left|right)(?:\s+side|\s+half)?$", low):
        return re.sub(r"^(?:snap|move|dock)\s+(?:(?:snap|move|dock)\s+)+", "snap ", low)
    if re.match(r"^(?:open|launch|start|close|minimize|maximize|restore|focus|switch\s+to|write|type|enter|draft|compose|generate|press|click|scroll|take|list|check|read|show|clear|approve|undo|redo|save)\b", low):
        # Only rewrite if it clearly carries Hindi postpositions/verbs like "kholo", "band karo", "likho", "laga do"
        if not re.search(r"\b(?:kholo|khol\s*do|band\s*kar|likho|laga\s*do|karo|kar\s*do|dikhao|neeche|upar|ruko)\b", low):
            return txt

    # Side-by-side tiling: "chrome aur notepad side by side laga do"
    m_tile = re.match(
        r"^([a-z\s]+?)\s+(?:aur|and)\s+([a-z\s]+?)\s+(?:ko\s+)?side\s*(?:by|-)\s*side(?:\s+(?:laga\s*do|rakh\s*do|lagao|kar\s*do|arrange\s*karo))?$",
        low,
    )
    if m_tile:
        a = re.sub(r"^(?:arrange|tile|put|place|split)\s+", "", m_tile.group(1).strip()).strip()
        b = m_tile.group(2).strip()
        return f"arrange {a} and {b} side by side"

    # YouTube search: "youtube kholo aur lofi music search karo" / "youtube par lofi search karo"
    m_yt = re.match(r"^youtube\s+(?:kholo\s+(?:aur|and)|par|pe|mein|me)\s+(.+?)\s+search\s*(?:karo|kar\s*do|kar\s*de)?$", low)
    if m_yt:
        return f"youtube {m_yt.group(1).strip()}"

    # Snap window left/right: "chrome left side laga do"
    m_snap = re.match(
        r"^([a-z\s]+?)\s+(?:ko\s+)?(left|right)(?:\s+side|\s+half)?(?:\s+(?:par|pe|mein|me))?(?:\s+(?:laga\s*do|lagao|rakh\s*do|kar\s*do|snap\s*karo))?$",
        low,
    )
    if m_snap:
        tgt = re.sub(r"^(?:snap|move|put|dock)\s+", "", m_snap.group(1).strip()).strip()
        if any(a in tgt for a in _KNOWN_APP_NAMES):
            return f"snap {tgt} {m_snap.group(2)}"

    # Close app: "chrome band karo" / "notepad ko band kar do"
    m_close = re.match(r"^([a-z\s]+?)\s+(?:ko\s+)?band(?:\s+(?:karo|kar\s*do|kar\s*de))?$", low)
    if m_close:
        return f"close {m_close.group(1).strip()}"

    # Open app / folder / website: "notepad kholo" / "youtube khol do" / "naye tab mein youtube kholo"
    low = re.sub(r"^naye\s+tab\s+mein\s+", "", low).strip()
    m_open = re.match(r"^([a-z0-9\s\.]+?)\s+(?:ko\s+)?(?:kholo|khol\s*do|khol\s*de|open\s*karo|open\s*kar\s*do|chalu\s*karo)$", low)
    if m_open:
        return f"open {m_open.group(1).strip()}"

    # Type shortcut: "notepad mein hello likho"
    m_type = re.match(r"^(.+?)\s+likho(?:\s+yaar)?$", low)
    if m_type:
        body = re.sub(r"^(?:notepad|word|is|ismein)\s+(?:mein|me|par)\s+", "", m_type.group(1)).strip()
        return f"write {body}"

    # "number 3 click karo" / "3 pe click karo"
    m_num = re.match(r"^(?:number\s+)?(\d{1,2})\s+(?:par|pe)?\s*click(?:\s+karo|\s+kar\s*do)?$", low)
    if m_num:
        return f"click {m_num.group(1)}"

    # Keep original English text untouched if no Hinglish pattern matched
    return txt


def parse_side_by_side_command(step: str) -> tuple[str, str] | None:
    """Parse 'arrange chrome and notepad side by side' -> ('chrome', 'notepad')."""
    low = step.lower().strip().rstrip(".,!?;:")
    low = re.sub(r"^(?:(?:arrange|tile|put|place|split)\s+){2,}", "arrange ", low)
    m = re.match(
        r"^(?:arrange|tile|put|place|split)\s+([a-z0-9\s]+?)\s+(?:and|&|with)\s+([a-z0-9\s]+?)\s+side\s*(?:by|-)\s*side$",
        low,
    )
    if m:
        left = re.sub(r"^(?:arrange|tile|put|place|split|the|my)\s+", "", m.group(1).strip()).strip()
        right = re.sub(r"^(?:arrange|tile|put|place|split|the|my)\s+", "", m.group(2).strip()).strip()
        if left and right:
            return left, right
    return None


def parse_snap_target_command(step: str) -> tuple[str, str] | None:
    """Parse 'snap notepad right' or 'move chrome to left' -> ('notepad', 'right')."""
    low = step.lower().strip().rstrip(".,!?;:")
    low = re.sub(r"^(?:(?:snap|move|put|dock)\s+){2,}", "snap ", low)
    m = re.match(r"^(?:snap|move|put|dock)\s+([a-z0-9\s]+?)\s+(?:to\s+(?:the\s+)?)?(left|right)(?:\s+side|\s+half)?$", low)
    if m:
        tgt = re.sub(r"^(?:snap|move|put|dock|the|my)\s+", "", m.group(1).strip()).strip()
        if tgt:
            return tgt, m.group(2).strip()
    return None


def fitted_half_placement(side: str, work_area: dict[str, int]) -> dict[str, int]:
    """Compute monitor work-area half rectangle for Jiwa-style side-by-side tiling."""
    x = int(work_area.get("left", 0))
    y = int(work_area.get("top", 0))
    w = max(320, int(work_area.get("width", 1920)))
    h = max(240, int(work_area.get("height", 1080)))
    half = w // 2
    if side == "right":
        return {"x": x + half, "y": y, "width": w - half, "height": h}
    return {"x": x, "y": y, "width": half, "height": h}


class JiwaControlGrid:
    """Stores numbered UI controls (#1, #2, ...) for hands-free 'show numbers' -> 'click 3'."""

    def __init__(self) -> None:
        self.items: dict[int, dict[str, Any]] = {}
        self.window_title: str = ""

    def set_controls(self, window_title: str, controls: list[dict[str, Any]]) -> list[dict[str, Any]]:
        self.window_title = window_title
        self.items = {}
        numbered: list[dict[str, Any]] = []
        for idx, ctrl in enumerate(controls[:20], start=1):
            entry = {**ctrl, "number": idx}
            self.items[idx] = entry
            numbered.append(entry)
        return numbered

    def get(self, number: int) -> dict[str, Any] | None:
        return self.items.get(int(number))

    def status(self) -> dict[str, Any]:
        return {
            "window_title": self.window_title,
            "count": len(self.items),
            "source_repo": "https://github.com/AryaBandhu/jiwa",
            "license": "MIT",
            "languages": ["en-US", "hi-IN", "en-IN"],
        }
