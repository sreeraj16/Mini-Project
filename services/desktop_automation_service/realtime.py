"""Real-time Windows Desktop Intelligence primitives:
- Multi-monitor enumeration (Win32 EnumDisplayMonitors)
- Low-latency frame capture with change detection (mss preferred, pure Win32 GDI + stdlib PNG fallback)
- Real cursor movement, drag-and-drop, window move/resize
- User mouse/keyboard takeover detection (never fight the user!)
- Visual desktop overlay annotation state manager
- Companion local pairing manager
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import struct
import sys
import threading
import time
import zlib
from ctypes import wintypes
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

# --- Win32 Structures ---


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


def list_monitors() -> list[dict[str, Any]]:
    """Enumerate real Windows displays via EnumDisplayMonitors + GetMonitorInfoW."""
    if sys.platform != "win32":
        return []
    user32 = ctypes.windll.user32
    monitors: list[dict[str, Any]] = []
    mon_enum_proc = ctypes.WINFUNCTYPE(
        ctypes.c_bool, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM
    )

    def _cb(hmon: int, _hdc: int, _rect: Any, _lparam: int) -> bool:
        info = _MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(_MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r = info.rcMonitor
            w = info.rcWork
            monitors.append(
                {
                    "index": len(monitors),
                    "device": info.szDevice,
                    "is_primary": bool(info.dwFlags & 1),
                    "bounds": {
                        "left": r.left,
                        "top": r.top,
                        "right": r.right,
                        "bottom": r.bottom,
                        "width": max(0, r.right - r.left),
                        "height": max(0, r.bottom - r.top),
                    },
                    "work_area": {
                        "left": w.left,
                        "top": w.top,
                        "right": w.right,
                        "bottom": w.bottom,
                        "width": max(0, w.right - w.left),
                        "height": max(0, w.bottom - w.top),
                    },
                }
            )
        return True

    try:
        user32.EnumDisplayMonitors(0, 0, mon_enum_proc(_cb), 0)
    except Exception:
        pass
    # Sort so primary is index 0
    monitors.sort(key=lambda m: (not m["is_primary"], m["bounds"]["left"], m["bounds"]["top"]))
    for idx, m in enumerate(monitors):
        m["index"] = idx
    return monitors


def get_cursor_pos() -> dict[str, int]:
    if sys.platform != "win32":
        return {"x": 0, "y": 0}
    pt = _POINT()
    if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
        return {"x": int(pt.x), "y": int(pt.y)}
    return {"x": 0, "y": 0}


def get_last_input_tick() -> int:
    if sys.platform != "win32":
        return 0
    lii = _LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
    if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
        return int(lii.dwTime)
    return 0


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _encode_rgb_png(rgb_bytes: bytes, width: int, height: int) -> bytes:
    """Zero-dependency pure-Python PNG encoder (fast zlib level 1)."""
    stride = width * 3
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # Filter type None
        row_start = y * stride
        raw.extend(rgb_bytes[row_start : row_start + stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=1)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def _downsample_bgra_to_rgb(bgra: bytes, src_w: int, src_h: int, dst_w: int, dst_h: int) -> bytes:
    """Nearest-neighbor downsample BGRA top-down DIB buffer to packed RGB bytes."""
    if dst_w == src_w and dst_h == src_h:
        out = bytearray(src_w * src_h * 3)
        out[0::3] = bgra[2::4]
        out[1::3] = bgra[1::4]
        out[2::3] = bgra[0::4]
        return bytes(out)
    out = bytearray(dst_w * dst_h * 3)
    src_stride = src_w * 4
    x_map = [min(src_w - 1, (x * src_w) // dst_w) * 4 for x in range(dst_w)]
    pos = 0
    for y in range(dst_h):
        sy = min(src_h - 1, (y * src_h) // dst_h)
        row_off = sy * src_stride
        for sx_off in x_map:
            idx = row_off + sx_off
            out[pos] = bgra[idx + 2]
            out[pos + 1] = bgra[idx + 1]
            out[pos + 2] = bgra[idx]
            pos += 3
    return bytes(out)


def _capture_region_gdi(left: int, top: int, width: int, height: int, max_width: int = 960) -> tuple[bytes, int, int]:
    """Capture a screen region via pure Win32 GDI BitBlt + GetDIBits and encode as PNG."""
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    hdc_screen = user32.GetDC(0)
    if not hdc_screen:
        raise RuntimeError("GetDC(0) returned null.")
    hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
    hbm = gdi32.CreateCompatibleBitmap(hdc_screen, width, height)
    old_obj = gdi32.SelectObject(hdc_mem, hbm)
    try:
        SRCCOPY = 0x00CC0020
        if not gdi32.BitBlt(hdc_mem, 0, 0, width, height, hdc_screen, left, top, SRCCOPY):
            raise RuntimeError("BitBlt screen capture failed.")
        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height  # top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB
        buf = ctypes.create_string_buffer(width * height * 4)
        rows = gdi32.GetDIBits(hdc_mem, hbm, 0, height, buf, ctypes.byref(bmi), 0)
        if rows <= 0:
            raise RuntimeError("GetDIBits returned 0 rows.")
        if max_width > 0 and width > max_width:
            dst_w = max_width
            dst_h = max(1, int(round(height * (max_width / width))))
        else:
            dst_w, dst_h = width, height
        rgb = _downsample_bgra_to_rgb(buf.raw, width, height, dst_w, dst_h)
        return _encode_rgb_png(rgb, dst_w, dst_h), dst_w, dst_h
    finally:
        gdi32.SelectObject(hdc_mem, old_obj)
        gdi32.DeleteObject(hbm)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(0, hdc_screen)


_SELF_DASHBOARD_KEYWORDS = (
    "orchestra ai",
    "orchestra —",
    "orchestra floating",
    "localhost:5173",
    "127.0.0.1:5173",
)
_SHELL_IGNORE_TITLES = frozenset({"program manager", "windows input experience", "settings"})


def is_orchestra_window(title: str) -> bool:
    """Return True if a window title belongs to the ORCHESTRA AI dashboard itself."""
    low = (title or "").strip().lower()
    if not low:
        return False
    return any(kw in low for kw in _SELF_DASHBOARD_KEYWORDS)


def find_non_orchestra_target_window(
    preferred_app_hint: str | None = None,
) -> dict[str, Any] | None:
    """Return the best visible Windows app window excluding the ORCHESTRA AI dashboard itself."""
    if sys.platform != "win32":
        return None
    user32 = ctypes.windll.user32
    candidates: list[dict[str, Any]] = []
    fg_hwnd = int(user32.GetForegroundWindow())
    enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        t_buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, t_buf, length + 1)
        title = t_buf.value.strip()
        if not title or title.lower() in _SHELL_IGNORE_TITLES or is_orchestra_window(title):
            return True
        cls_buf = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, cls_buf, 128)
        if cls_buf.value in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW"):
            return True
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w < 180 or h < 120:
            return True
        candidates.append(
            {
                "hwnd": int(hwnd),
                "title": title,
                "class_name": cls_buf.value,
                "is_foreground": int(hwnd) == fg_hwnd,
                "bounds": {
                    "left": rect.left,
                    "top": rect.top,
                    "right": rect.right,
                    "bottom": rect.bottom,
                    "width": w,
                    "height": h,
                },
            }
        )
        return True

    try:
        user32.EnumWindows(enum_proc_type(_cb), 0)
    except Exception:
        return None

    if not candidates:
        return None
    if preferred_app_hint:
        q = preferred_app_hint.strip().lower().removesuffix(".exe")
        match = next((c for c in candidates if q and (q in c["title"].lower() or q in c["class_name"].lower())), None)
        if match is not None:
            return match
    fg_match = next((c for c in candidates if c["is_foreground"]), None)
    return fg_match or candidates[0]


def capture_display_frame(
    *,
    display_index: int = 0,
    max_width: int = 960,
    quality: int = 75,
    interactive_desktop: bool = True,
    mode: str = "active_app",
    preferred_app_hint: str | None = None,
) -> dict[str, Any]:
    """Capture a live frame from either the target non-ORCHESTRA app window ('active_app')
    to prevent recursive mirror-of-mirrors, or the full monitor ('display').

    Returns honest error metadata instead of any fabricated image when unavailable.
    """
    t0 = time.monotonic()
    if sys.platform != "win32":
        return {
            "ok": False,
            "error": "Live desktop capture requires Windows (win32).",
            "engine": "none",
            "display_index": display_index,
        }
    if not interactive_desktop:
        return {
            "ok": False,
            "error": "Backend is running inside an isolated desktop session instead of WinSta0\\Default. Launch via START-ORCHESTRA.bat to stream your real desktop.",
            "engine": "none",
            "display_index": display_index,
        }

    monitors = list_monitors()
    if not monitors:
        w = int(ctypes.windll.user32.GetSystemMetrics(0))
        h = int(ctypes.windll.user32.GetSystemMetrics(1))
        mon_bounds = {"left": 0, "top": 0, "width": w, "height": h}
    else:
        safe_idx = max(0, min(display_index, len(monitors) - 1))
        mon_bounds = monitors[safe_idx]["bounds"]
        display_index = safe_idx

    target_window: dict[str, Any] | None = None
    if mode == "active_app":
        target_window = find_non_orchestra_target_window(preferred_app_hint)
        if target_window is None:
            return {
                "ok": False,
                "mirror_excluded": True,
                "mode": "active_app",
                "error": "No external app window visible — ORCHESTRA dashboard is excluded to avoid mirror-of-mirrors. Open an app (e.g., Notepad) or switch to Full Display.",
                "engine": "none",
                "display_index": display_index,
            }
        tb = target_window["bounds"]
        # Clamp window crop to virtual screen bounds cleanly
        vx = int(ctypes.windll.user32.GetSystemMetrics(76))
        vy = int(ctypes.windll.user32.GetSystemMetrics(77))
        vw = int(ctypes.windll.user32.GetSystemMetrics(78)) or mon_bounds["width"]
        vh = int(ctypes.windll.user32.GetSystemMetrics(79)) or mon_bounds["height"]
        cl_left = max(vx, tb["left"])
        cl_top = max(vy, tb["top"])
        cl_right = min(vx + vw, tb["right"])
        cl_bottom = min(vy + vh, tb["bottom"])
        bounds = {
            "left": cl_left,
            "top": cl_top,
            "width": max(1, cl_right - cl_left),
            "height": max(1, cl_bottom - cl_top),
        }
    else:
        bounds = mon_bounds

    # Clamp scale by quality slider (10..100 -> 480..1280px max width when caller uses default)
    eff_max_w = max(320, min(1600, max_width))
    if quality < 45:
        eff_max_w = min(eff_max_w, 640)
    elif quality < 70:
        eff_max_w = min(eff_max_w, 860)

    engine = "win32_gdi"
    png_bytes: bytes = b""
    out_w = bounds["width"]
    out_h = bounds["height"]

    # Prefer mss + optional Pillow if installed
    try:
        import mss  # type: ignore[import-not-found]
        from mss import tools  # type: ignore[import-not-found]

        with mss.mss() as sct:
            mon_arg = {
                "left": bounds["left"],
                "top": bounds["top"],
                "width": bounds["width"],
                "height": bounds["height"],
            }
            img = sct.grab(mon_arg)
            try:
                from io import BytesIO
                from PIL import Image  # type: ignore[import-not-found]

                pil = Image.frombytes("RGB", img.size, img.rgb)
                if pil.width > eff_max_w:
                    new_h = max(1, int(round(pil.height * (eff_max_w / pil.width))))
                    pil = pil.resize((eff_max_w, new_h), Image.Resampling.BILINEAR)
                bio = BytesIO()
                pil.save(bio, format="JPEG", quality=max(20, min(95, quality)))
                frame_bytes = bio.getvalue()
                mime = "image/jpeg"
                out_w, out_h = pil.width, pil.height
                engine = "mss_jpeg"
            except ImportError:
                frame_bytes = tools.to_png(img.rgb, img.size)
                mime = "image/png"
                out_w, out_h = img.size
                engine = "mss_png"
            png_bytes = frame_bytes
    except ImportError:
        try:
            png_bytes, out_w, out_h = _capture_region_gdi(
                bounds["left"],
                bounds["top"],
                max(1, bounds["width"]),
                max(1, bounds["height"]),
                max_width=eff_max_w,
            )
            mime = "image/png"
            engine = "win32_gdi"
        except Exception as exc:
            return {
                "ok": False,
                "error": f"Desktop capture failed: {exc}",
                "engine": "win32_gdi",
                "display_index": display_index,
            }
    except Exception as exc:
        try:
            png_bytes, out_w, out_h = _capture_region_gdi(
                bounds["left"],
                bounds["top"],
                max(1, bounds["width"]),
                max(1, bounds["height"]),
                max_width=eff_max_w,
            )
            mime = "image/png"
            engine = "win32_gdi"
        except Exception:
            return {
                "ok": False,
                "error": f"Desktop capture failed: {exc}",
                "engine": "mss",
                "display_index": display_index,
            }

    frame_hash = hashlib.md5(png_bytes[:: max(1, len(png_bytes) // 2048)], usedforsecurity=False).hexdigest()[:16]
    return {
        "ok": True,
        "mode": mode,
        "target_window_title": target_window["title"] if target_window else None,
        "engine": engine,
        "mime": mime,
        "display_index": display_index,
        "width": out_w,
        "height": out_h,
        "source_bounds": bounds,
        "size_bytes": len(png_bytes),
        "frame_hash": frame_hash,
        "cursor": get_cursor_pos(),
        "latency_ms": int((time.monotonic() - t0) * 1000),
        "captured_at": datetime.now(UTC).isoformat(),
        "data_b64": base64.b64encode(png_bytes).decode("ascii"),
    }


def move_cursor_smooth(
    target_x: int,
    target_y: int,
    *,
    speed: float = 1.0,
    should_abort: Any | None = None,
) -> dict[str, Any]:
    """Smoothly move the real Windows cursor respecting speed (0.2x - 3.0x) and takeover abort."""
    if sys.platform != "win32":
        return {"ok": False, "error": "Cursor control requires Windows."}
    cur = get_cursor_pos()
    sx, sy = cur["x"], cur["y"]
    dx, dy = target_x - sx, target_y - sy
    dist = (dx * dx + dy * dy) ** 0.5
    safe_speed = max(0.2, min(3.0, float(speed)))
    steps = max(1, min(30, int(dist / (35 * safe_speed))))
    step_delay = max(0.004, min(0.03, 0.012 / safe_speed))
    user32 = ctypes.windll.user32
    for i in range(1, steps + 1):
        if should_abort and should_abort():
            return {"ok": False, "aborted_by_user": True, "cursor": get_cursor_pos()}
        t = i / steps
        # Ease-out cubic
        ease = 1 - (1 - t) ** 3
        nx = int(round(sx + dx * ease))
        ny = int(round(sy + dy * ease))
        user32.SetCursorPos(nx, ny)
        time.sleep(step_delay)
    return {"ok": True, "cursor": get_cursor_pos()}


def drag_and_drop_win32(
    from_x: int,
    from_y: int,
    to_x: int,
    to_y: int,
    *,
    speed: float = 1.0,
    button: str = "left",
    should_abort: Any | None = None,
) -> dict[str, Any]:
    if sys.platform != "win32":
        return {"ok": False, "error": "Drag-and-drop requires Windows."}
    user32 = ctypes.windll.user32
    move_res = move_cursor_smooth(from_x, from_y, speed=speed, should_abort=should_abort)
    if not move_res.get("ok"):
        return move_res
    down_flag = 0x0008 if button == "right" else 0x0002
    up_flag = 0x0010 if button == "right" else 0x0004
    user32.mouse_event(down_flag, 0, 0, 0, 0)
    time.sleep(0.05)
    try:
        drag_res = move_cursor_smooth(to_x, to_y, speed=max(0.4, speed * 0.8), should_abort=should_abort)
        if not drag_res.get("ok"):
            return drag_res
        time.sleep(0.04)
    finally:
        user32.mouse_event(up_flag, 0, 0, 0, 0)
    return {"ok": True, "from": {"x": from_x, "y": from_y}, "to": {"x": to_x, "y": to_y}, "cursor": get_cursor_pos()}


def move_resize_window_win32(hwnd: int, x: int, y: int, width: int, height: int) -> bool:
    if sys.platform != "win32" or not hwnd:
        return False
    return bool(ctypes.windll.user32.MoveWindow(int(hwnd), int(x), int(y), max(120, int(width)), max(80, int(height)), True))


# --- User Takeover Controller ---


@dataclass
class TakeoverState:
    takeover_active: bool = False
    reason: str | None = None
    since: str | None = None
    ai_active: bool = False
    pause_on_user_input: bool = True
    cursor_speed: float = 1.0
    execution_speed: float = 1.0
    last_ai_cursor: tuple[int, int] | None = None
    last_ai_input_tick: int = 0
    last_known_user_cursor: tuple[int, int] | None = None
    takeover_count: int = 0
    reobserve_required: bool = False


class TakeoverController:
    """Guarantees the AI NEVER fights the user's real mouse or keyboard."""

    def __init__(self, move_threshold_px: int = 45) -> None:
        self._lock = threading.Lock()
        self._threshold = move_threshold_px
        self._state = TakeoverState()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "takeover_active": self._state.takeover_active,
                "reason": self._state.reason,
                "since": self._state.since,
                "ai_active": self._state.ai_active,
                "pause_on_user_input": self._state.pause_on_user_input,
                "cursor_speed": self._state.cursor_speed,
                "execution_speed": self._state.execution_speed,
                "takeover_count": self._state.takeover_count,
                "reobserve_required": self._state.reobserve_required,
                "cursor": get_cursor_pos(),
            }

    def configure(
        self,
        *,
        pause_on_user_input: bool | None = None,
        cursor_speed: float | None = None,
        execution_speed: float | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if pause_on_user_input is not None:
                self._state.pause_on_user_input = bool(pause_on_user_input)
            if cursor_speed is not None:
                self._state.cursor_speed = max(0.2, min(3.0, float(cursor_speed)))
            if execution_speed is not None:
                self._state.execution_speed = max(0.2, min(3.0, float(execution_speed)))
        return self.status()

    def begin_ai_action(self) -> None:
        with self._lock:
            self._state.ai_active = True
            cur = get_cursor_pos()
            self._state.last_ai_cursor = (cur["x"], cur["y"])
            self._state.last_ai_input_tick = get_last_input_tick()

    def record_ai_cursor(self, x: int, y: int) -> None:
        with self._lock:
            self._state.last_ai_cursor = (int(x), int(y))
            self._state.last_ai_input_tick = get_last_input_tick()

    def end_ai_action(self) -> None:
        with self._lock:
            self._state.ai_active = False

    def engage_manual(self, reason: str = "User took manual control") -> dict[str, Any]:
        with self._lock:
            if not self._state.takeover_active:
                self._state.takeover_count += 1
            self._state.takeover_active = True
            self._state.reason = reason
            self._state.since = datetime.now(UTC).isoformat()
            self._state.ai_active = False
            self._state.reobserve_required = True
        return self.status()

    def hand_back(self) -> dict[str, Any]:
        with self._lock:
            self._state.takeover_active = False
            self._state.reason = None
            self._state.since = None
            self._state.reobserve_required = True
            cur = get_cursor_pos()
            self._state.last_ai_cursor = (cur["x"], cur["y"])
            self._state.last_ai_input_tick = get_last_input_tick()
        return self.status()

    def check_user_interference(self, *, live_cursor: dict[str, int] | None = None) -> bool:
        """Return True if user moved mouse unexpectedly while AI was operating."""
        with self._lock:
            if not self._state.pause_on_user_input or not self._state.ai_active:
                return self._state.takeover_active
            if self._state.takeover_active:
                return True
            if self._state.last_ai_cursor is None:
                return False
            cur = live_cursor or get_cursor_pos()
            dx = abs(cur["x"] - self._state.last_ai_cursor[0])
            dy = abs(cur["y"] - self._state.last_ai_cursor[1])
            if dx > self._threshold or dy > self._threshold:
                self._state.takeover_active = True
                self._state.takeover_count += 1
                self._state.reason = f"Detected physical mouse movement ({dx}px, {dy}px) — AI input suspended."
                self._state.since = datetime.now(UTC).isoformat()
                self._state.ai_active = False
                self._state.reobserve_required = True
                self._state.last_known_user_cursor = (cur["x"], cur["y"])
                return True
            return False

    def is_takeover_active(self) -> bool:
        with self._lock:
            return self._state.takeover_active


# --- Visual Overlay Annotation Manager ---


@dataclass
class OverlayItem:
    id: str
    overlay_type: str  # circle | highlight | arrow | label | click_intent
    x: int
    y: int
    width: int = 80
    height: int = 44
    to_x: int | None = None
    to_y: int | None = None
    label: str = ""
    color: str = "#38bdf8"
    ttl_seconds: float = 6.0
    created_at: float = field(default_factory=time.monotonic)
    created_iso: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def to_dict(self) -> dict[str, Any]:
        remaining = max(0.0, self.ttl_seconds - (time.monotonic() - self.created_at))
        return {
            "id": self.id,
            "overlay_type": self.overlay_type,
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "to_x": self.to_x,
            "to_y": self.to_y,
            "label": self.label,
            "color": self.color,
            "ttl_seconds": self.ttl_seconds,
            "remaining_seconds": round(remaining, 2),
            "created_at": self.created_iso,
        }


class OverlayManager:
    """Manages non-blocking transparent click-through visual annotations."""

    ALLOWED_TYPES = frozenset({"circle", "highlight", "arrow", "label", "click_intent"})

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.enabled: bool = True
        self.default_color: str = "#38bdf8"
        self.default_ttl_seconds: float = 6.0
        self.opacity: float = 0.92
        self.stroke_width: int = 3
        self._items: list[OverlayItem] = []

    def _prune_unlocked(self) -> None:
        now = time.monotonic()
        self._items = [it for it in self._items if (now - it.created_at) < it.ttl_seconds]

    def config(self) -> dict[str, Any]:
        with self._lock:
            self._prune_unlocked()
            return {
                "enabled": self.enabled,
                "default_color": self.default_color,
                "default_ttl_seconds": self.default_ttl_seconds,
                "opacity": self.opacity,
                "stroke_width": self.stroke_width,
                "active_count": len(self._items),
            }

    def update_config(
        self,
        *,
        enabled: bool | None = None,
        default_color: str | None = None,
        default_ttl_seconds: float | None = None,
        opacity: float | None = None,
        stroke_width: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if enabled is not None:
                self.enabled = bool(enabled)
                if not self.enabled:
                    self._items.clear()
            if default_color:
                self.default_color = str(default_color)[:24]
            if default_ttl_seconds is not None:
                self.default_ttl_seconds = max(1.0, min(60.0, float(default_ttl_seconds)))
            if opacity is not None:
                self.opacity = max(0.15, min(1.0, float(opacity)))
            if stroke_width is not None:
                self.stroke_width = max(1, min(10, int(stroke_width)))
        return self.config()

    def add(
        self,
        *,
        overlay_type: str = "highlight",
        x: int = 100,
        y: int = 100,
        width: int = 120,
        height: int = 44,
        to_x: int | None = None,
        to_y: int | None = None,
        label: str = "",
        color: str | None = None,
        ttl_seconds: float | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            self._prune_unlocked()
            if not self.enabled:
                return None
            otype = overlay_type if overlay_type in self.ALLOWED_TYPES else "highlight"
            item = OverlayItem(
                id=f"ov_{uuid4().hex[:8]}",
                overlay_type=otype,
                x=int(x),
                y=int(y),
                width=max(12, int(width)),
                height=max(12, int(height)),
                to_x=int(to_x) if to_x is not None else None,
                to_y=int(to_y) if to_y is not None else None,
                label=str(label)[:140],
                color=str(color or self.default_color)[:24],
                ttl_seconds=max(1.0, min(60.0, float(ttl_seconds or self.default_ttl_seconds))),
            )
            self._items.append(item)
            if len(self._items) > 20:
                self._items = self._items[-20:]
            return item.to_dict()

    def list_active(self) -> list[dict[str, Any]]:
        with self._lock:
            self._prune_unlocked()
            return [it.to_dict() for it in self._items]

    def remove(self, overlay_id: str) -> bool:
        with self._lock:
            before = len(self._items)
            self._items = [it for it in self._items if it.id != overlay_id]
            return len(self._items) < before

    def clear(self) -> int:
        with self._lock:
            count = len(self._items)
            self._items.clear()
            return count


# --- Local Companion Pairing Manager ---


class PairingManager:
    """Short-lived 6-digit pairing code manager for local desktop companion security."""

    def __init__(self, expected_token: str) -> None:
        self._expected_token = expected_token
        self._lock = threading.Lock()
        self._code: str | None = None
        self._expires_at: float = 0.0
        self._paired_clients: dict[str, dict[str, Any]] = {}

    def generate_code(self, ttl_seconds: int = 300) -> dict[str, Any]:
        import secrets

        code = f"{secrets.randbelow(1_000_000):06d}"
        with self._lock:
            self._code = code
            self._expires_at = time.monotonic() + ttl_seconds
        return {"pairing_code": code, "expires_in_seconds": ttl_seconds}

    def pair(self, *, code: str, client_name: str = "desktop-ui") -> dict[str, Any] | None:
        with self._lock:
            if not self._code or time.monotonic() > self._expires_at:
                return None
            if code.strip() != self._code:
                return None
            self._code = None
            cid = f"cmp_{uuid4().hex[:10]}"
            self._paired_clients[cid] = {
                "client_id": cid,
                "client_name": client_name[:80],
                "paired_at": datetime.now(UTC).isoformat(),
            }
            return {"client_id": cid, "token": self._expected_token, "client_name": client_name}

    def list_paired(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._paired_clients.values())
