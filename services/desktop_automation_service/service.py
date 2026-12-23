"""H. Desktop Automation Service — comprehensive Windows live control (Win32/UIA, telemetry, window ops, media, clipboard, typing, screenshot, E-STOP)."""

from __future__ import annotations

import ctypes
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import webbrowser
from ctypes import wintypes
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.enums import DesktopStrategy
from packages.contracts.errors import ErrorCode, PermissionDeniedError
from packages.core.db_models import AppPermissionRow, DesktopActionRow
from packages.core.estop import EmergencyStopController
from services.desktop_automation_service.jiwa_engine import JiwaControlGrid, fitted_half_placement
from services.desktop_automation_service.freefall_grammar import (
    FreefallEngine,
    FreefallMode,
    SixClockSample,
    evaluate_safety_gate,
    parse_line_command,
)
from services.desktop_automation_service.realtime import (
    OverlayManager,
    TakeoverController,
    capture_display_frame,
    drag_and_drop_win32,
    get_cursor_pos,
    list_monitors,
    move_cursor_smooth,
    move_resize_window_win32,
)

DIALOG_SENSITIVE_KEYWORDS = (
    "delete",
    "overwrite",
    "replace",
    "permission",
    "administrator",
    "user account control",
    "security warning",
    "trust this",
    "error",
    "crash",
    "not responding",
)

# NOTE: Raw arbitrary shells (cmd.exe / powershell.exe) are intentionally excluded from auto-launch allowlist
# to prevent indirect prompt-injection RCE. Use typed controllers for OS operations instead.
DEFAULT_ALLOWLIST_APPS = [
    {"app_name": "File Explorer", "executable_path": "explorer.exe", "window_class_pattern": "CabinetWClass"},
    {"app_name": "Notepad", "executable_path": "notepad.exe", "window_class_pattern": "Notepad"},
    {"app_name": "Calculator", "executable_path": "calc.exe", "window_class_pattern": "ApplicationFrameWindow"},
    {"app_name": "Paint", "executable_path": "mspaint.exe", "window_class_pattern": "MSPaintApp"},
    {"app_name": "Snipping Tool", "executable_path": "snippingtool.exe", "window_class_pattern": "Microsoft-Windows-SnipperToolbar"},
    {"app_name": "WordPad", "executable_path": "write.exe", "window_class_pattern": "WordPadClass"},
    {"app_name": "Control Panel", "executable_path": "control.exe", "window_class_pattern": "CabinetWClass"},
    {"app_name": "Task Manager", "executable_path": "taskmgr.exe", "window_class_pattern": "TaskManagerWindow"},
    {"app_name": "VS Code", "executable_path": "Code.exe", "window_class_pattern": "Chrome_WidgetWin_1"},
    {"app_name": "Microsoft Word", "executable_path": "WINWORD.EXE", "window_class_pattern": "OpusApp"},
    {"app_name": "Microsoft Excel", "executable_path": "EXCEL.EXE", "window_class_pattern": "XLMAIN"},
    {"app_name": "Microsoft PowerPoint", "executable_path": "POWERPNT.EXE", "window_class_pattern": "PPTFrameClass"},
    {"app_name": "Outlook", "executable_path": "OUTLOOK.EXE", "window_class_pattern": "rctrl_renwnd32"},
    {"app_name": "OneNote", "executable_path": "ONENOTE.EXE", "window_class_pattern": "Framework::CFrame"},
    {"app_name": "Google Chrome", "executable_path": "chrome.exe", "window_class_pattern": "Chrome_WidgetWin_1"},
    {"app_name": "Microsoft Edge", "executable_path": "msedge.exe", "window_class_pattern": "Chrome_WidgetWin_1"},
    {"app_name": "Firefox", "executable_path": "firefox.exe", "window_class_pattern": "MozillaWindowClass"},
    {"app_name": "Brave", "executable_path": "brave.exe", "window_class_pattern": "Chrome_WidgetWin_1"},
    {"app_name": "VLC", "executable_path": "vlc.exe", "window_class_pattern": "Qt5QWindowIcon"},
    {"app_name": "Spotify", "executable_path": "spotify.exe", "window_class_pattern": "Chrome_WidgetWin_1"},
    {"app_name": "Discord", "executable_path": "discord.exe", "window_class_pattern": "Chrome_WidgetWin_1"},
    {"app_name": "Slack", "executable_path": "slack.exe", "window_class_pattern": "Chrome_WidgetWin_1"},
    {"app_name": "Zoom", "executable_path": "zoom.exe", "window_class_pattern": "ZPContentViewWndClass"},
    {"app_name": "Telegram", "executable_path": "telegram.exe", "window_class_pattern": "Qt51515QWindowIcon"},
    {"app_name": "Microsoft Teams", "executable_path": "ms-teams:", "window_class_pattern": "TeamsWebView"},
    {"app_name": "WhatsApp", "executable_path": "whatsapp:", "window_class_pattern": "ApplicationFrameWindow"},
    {"app_name": "Photos", "executable_path": "ms-photos:", "window_class_pattern": "ApplicationFrameWindow"},
    {"app_name": "Camera", "executable_path": "microsoft.windows.camera:", "window_class_pattern": "ApplicationFrameWindow"},
    {"app_name": "Clock", "executable_path": "ms-clock:", "window_class_pattern": "ApplicationFrameWindow"},
    {"app_name": "Calendar", "executable_path": "outlookcal:", "window_class_pattern": "ApplicationFrameWindow"},
    {"app_name": "Mail", "executable_path": "outlookmail:", "window_class_pattern": "ApplicationFrameWindow"},
    {"app_name": "Microsoft Store", "executable_path": "ms-windows-store:", "window_class_pattern": "ApplicationFrameWindow"},
]

APP_ALIASES: dict[str, str] = {
    "explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "files": "explorer.exe",
    "my computer": "explorer.exe",
    "this pc": "explorer.exe",
    "notepad": "notepad.exe",
    "note": "notepad.exe",
    "notes": "notepad.exe",
    "note pad": "notepad.exe",
    "wordpad": "write.exe",
    "word pad": "write.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "paint": "mspaint.exe",
    "mspaint": "mspaint.exe",
    "ms paint": "mspaint.exe",
    "snipping tool": "snippingtool.exe",
    "snip": "snippingtool.exe",
    "control panel": "control.exe",
    "task manager": "taskmgr.exe",
    "taskmgr": "taskmgr.exe",
    "vscode": "Code.exe",
    "vs code": "Code.exe",
    "visual studio code": "Code.exe",
    "code": "Code.exe",
    "word": "WINWORD.EXE",
    "microsoft word": "WINWORD.EXE",
    "ms word": "WINWORD.EXE",
    "excel": "EXCEL.EXE",
    "microsoft excel": "EXCEL.EXE",
    "ms excel": "EXCEL.EXE",
    "powerpoint": "POWERPNT.EXE",
    "power point": "POWERPNT.EXE",
    "ppt": "POWERPNT.EXE",
    "outlook": "OUTLOOK.EXE",
    "onenote": "ONENOTE.EXE",
    "one note": "ONENOTE.EXE",
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "browser": "chrome.exe",
    "edge": "msedge.exe",
    "microsoft edge": "msedge.exe",
    "firefox": "firefox.exe",
    "mozilla": "firefox.exe",
    "brave": "brave.exe",
    "vlc": "vlc.exe",
    "media player": "vlc.exe",
    "spotify": "spotify.exe",
    "music": "spotify.exe",
    "discord": "discord.exe",
    "slack": "slack.exe",
    "zoom": "zoom.exe",
    "telegram": "telegram.exe",
    "teams": "ms-teams:",
    "microsoft teams": "ms-teams:",
    "whatsapp": "whatsapp:",
    "whats app": "whatsapp:",
    "photos": "ms-photos:",
    "gallery": "ms-photos:",
    "camera": "microsoft.windows.camera:",
    "clock": "ms-clock:",
    "alarm": "ms-clock:",
    "timer": "ms-clock:",
    "calendar": "outlookcal:",
    "mail": "outlookmail:",
    "email": "outlookmail:",
    "store": "ms-windows-store:",
    "microsoft store": "ms-windows-store:",
}

SETTINGS_URI_MAP: dict[str, str] = {
    "settings": "ms-settings:",
    "display": "ms-settings:display",
    "screen": "ms-settings:display",
    "sound": "ms-settings:sound",
    "audio": "ms-settings:sound",
    "volume": "ms-settings:sound",
    "wifi": "ms-settings:network-wifi",
    "wi-fi": "ms-settings:network-wifi",
    "network": "ms-settings:network",
    "internet": "ms-settings:network",
    "bluetooth": "ms-settings:bluetooth",
    "apps": "ms-settings:appsfeatures",
    "storage": "ms-settings:storagesense",
    "battery": "ms-settings:batterysaver",
    "power": "ms-settings:powersleep",
    "privacy": "ms-settings:privacy",
    "security": "ms-settings:windowsdefender",
    "update": "ms-settings:windowsupdate",
    "windows update": "ms-settings:windowsupdate",
    "notifications": "ms-settings:notifications",
    "personalization": "ms-settings:personalization",
    "theme": "ms-settings:personalization",
    "about": "ms-settings:about",
    "system": "ms-settings:about",
}

# Win32 virtual keys for media/volume
_VK_MEDIA = {
    "mute": 0xAD,
    "unmute": 0xAD,
    "volume_down": 0xAE,
    "volume_up": 0xAF,
    "next_track": 0xB0,
    "prev_track": 0xB1,
    "play_pause": 0xB3,
}


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


def get_system_telemetry() -> dict[str, Any]:
    """Real live Windows hardware/OS telemetry via stdlib + Win32 ctypes (zero extra deps)."""
    disk = shutil.disk_usage(Path.home().anchor or "C:\\")
    info: dict[str, Any] = {
        "hostname": platform.node(),
        "os": f"{platform.system()} {platform.release()}",
        "os_version": platform.version(),
        "architecture": platform.machine(),
        "cpu_cores": os.cpu_count() or 1,
        "disk_total_gb": round(disk.total / (1024**3), 1),
        "disk_used_gb": round(disk.used / (1024**3), 1),
        "disk_free_gb": round(disk.free / (1024**3), 1),
        "disk_percent": round((disk.used / disk.total) * 100, 1) if disk.total else 0.0,
        "ram_total_gb": 0.0,
        "ram_used_gb": 0.0,
        "ram_percent": 0.0,
        "screen_width": 0,
        "screen_height": 0,
        "uptime_hours": 0.0,
        "foreground_window": _get_foreground_window_title(),
        "timestamp": datetime.now(UTC).isoformat(),
    }
    if sys.platform == "win32":
        try:
            mem = _MEMORYSTATUSEX()
            mem.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
                total = mem.ullTotalPhys
                avail = mem.ullAvailPhys
                info["ram_total_gb"] = round(total / (1024**3), 1)
                info["ram_used_gb"] = round((total - avail) / (1024**3), 1)
                info["ram_percent"] = float(mem.dwMemoryLoad)
            info["screen_width"] = int(ctypes.windll.user32.GetSystemMetrics(0))
            info["screen_height"] = int(ctypes.windll.user32.GetSystemMetrics(1))
            ms = ctypes.windll.kernel32.GetTickCount64()
            info["uptime_hours"] = round(ms / (1000 * 3600), 1)
        except Exception:
            pass
    return info


def _enumerate_windows_win32() -> list[dict[str, Any]]:
    if sys.platform != "win32":
        return []
    user32 = ctypes.windll.user32
    windows: list[dict[str, Any]] = []
    enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        title_buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title_buf, length + 1)
        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls_buf, 256)
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        title = title_buf.value.strip()
        if not title:
            return True
        is_dialog = cls_buf.value == "#32770" or any(
            kw in title.lower() for kw in DIALOG_SENSITIVE_KEYWORDS
        )
        windows.append(
            {
                "hwnd": int(hwnd),
                "pid": int(pid.value),
                "title": title,
                "class_name": cls_buf.value,
                "bounds": {
                    "left": rect.left,
                    "top": rect.top,
                    "right": rect.right,
                    "bottom": rect.bottom,
                    "width": max(0, rect.right - rect.left),
                    "height": max(0, rect.bottom - rect.top),
                },
                "is_dialog": is_dialog,
            }
        )
        return True

    user32.EnumWindows(enum_proc_type(_callback), 0)
    return windows


def _get_foreground_window_title() -> str:
    if sys.platform != "win32":
        return ""
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value.strip()


def _detect_sensitive_dialogs(windows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [w for w in windows if w.get("is_dialog")]


def _get_current_desktop_name() -> str:
    if sys.platform != "win32":
        return "non-win32"
    try:
        u = ctypes.windll.user32
        k = ctypes.windll.kernel32
        h = u.GetThreadDesktop(k.GetCurrentThreadId())
        buf = ctypes.create_unicode_buffer(256)
        u.GetUserObjectInformationW(h, 2, buf, 512, ctypes.byref(ctypes.c_ulong()))
        return buf.value or "unknown"
    except Exception:
        return "unknown"


def _is_interactive_default_desktop() -> bool:
    if sys.platform != "win32":
        return False
    return _get_current_desktop_name().lower() == "default"


def _check_optional_capabilities() -> dict[str, bool]:
    caps = {
        "win32_ctypes": sys.platform == "win32",
        "interactive_desktop": _is_interactive_default_desktop(),
        "native_screenshot": sys.platform == "win32",
        "window_controls": sys.platform == "win32",
        "media_controls": sys.platform == "win32",
        "clipboard_control": sys.platform == "win32",
        "pywinauto_uia": False,
        "mss_capture": False,
        "cv_ocr": False,
    }
    for pkg, key in (("pywinauto", "pywinauto_uia"), ("mss", "mss_capture"), ("cv2", "cv_ocr")):
        try:
            __import__(pkg)
            caps[key] = True
        except ImportError:
            caps[key] = False
    return caps


def _capture_screen_png(dest_path: Path) -> tuple[bool, str | None, str]:
    if sys.platform != "win32":
        return False, "Desktop screenshot requires win32 platform.", "none"
    try:
        import mss  # type: ignore[import-not-found]
        from mss import tools  # type: ignore[import-not-found]

        with mss.mss() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            img = sct.grab(mon)
            tools.to_png(img.rgb, img.size, output=str(dest_path))
        if dest_path.exists() and dest_path.stat().st_size > 0:
            return True, None, "mss"
    except ImportError:
        pass
    except Exception:
        pass

    escaped = str(dest_path.resolve()).replace("'", "''")
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
        "$b = [System.Windows.Forms.SystemInformation]::VirtualScreen; "
        "$bmp = New-Object System.Drawing.Bitmap($b.Width, $b.Height); "
        "$g = [System.Drawing.Graphics]::FromImage($bmp); "
        "$g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size); "
        f"$bmp.Save('{escaped}', [System.Drawing.Imaging.ImageFormat]::Png); "
        "$g.Dispose(); $bmp.Dispose();"
    )
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if proc.returncode == 0 and dest_path.exists() and dest_path.stat().st_size > 0:
            return True, None, "dotnet_gdi"
        return False, (proc.stderr or proc.stdout or "Screenshot failed").strip()[:400], "dotnet_gdi"
    except Exception as exc:
        return False, str(exc), "dotnet_gdi"


_VK_NAMED: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "alt": 0x12,
    "escape": 0x1B,
    "esc": 0x1B,
    "space": 0x20,
    "page_up": 0x21,
    "page_down": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "delete": 0x2E,
    "win": 0x5B,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f11": 0x7A,
    "f12": 0x7B,
    "plus": 0xBB,
    "minus": 0xBD,
}


def _send_vk(vk_code: int, *, ctrl: bool = False, alt: bool = False, shift: bool = False, win: bool = False) -> None:
    if sys.platform != "win32":
        return
    user32 = ctypes.windll.user32
    mods: list[int] = []
    if ctrl:
        mods.append(0x11)
    if alt:
        mods.append(0x12)
    if shift:
        mods.append(0x10)
    if win:
        mods.append(0x5B)
    for m in mods:
        user32.keybd_event(m, 0, 0, 0)
    user32.keybd_event(vk_code, 0, 0, 0)
    time.sleep(0.03)
    user32.keybd_event(vk_code, 0, 2, 0)
    for m in reversed(mods):
        user32.keybd_event(m, 0, 2, 0)


_BLOCKED_AUTO_CLICK_KEYWORDS = (
    "delete",
    "remove",
    "uninstall",
    "format",
    "erase",
    "reset pc",
    "shut down",
    "shutdown",
    "restart",
    "allow this app",
    "user account control",
    "administrator",
)

KNOWN_USER_FOLDERS: dict[str, str] = {
    "downloads": "Downloads",
    "download": "Downloads",
    "documents": "Documents",
    "docs": "Documents",
    "my documents": "Documents",
    "desktop": "Desktop",
    "pictures": "Pictures",
    "photos folder": "Pictures",
    "videos": "Videos",
    "music folder": "Music",
    "home": "",
}


def _enumerate_child_controls_win32(hwnd: int, limit: int = 40) -> list[dict[str, Any]]:
    """Read real visible child controls (buttons, labels, edits) of any Windows app using pure Win32 ctypes."""
    if sys.platform != "win32" or not hwnd:
        return []
    user32 = ctypes.windll.user32
    controls: list[dict[str, Any]] = []
    enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def _cb(child_hwnd: int, _lparam: int) -> bool:
        if len(controls) >= limit:
            return False
        if not user32.IsWindowVisible(child_hwnd):
            return True
        length = user32.GetWindowTextLengthW(child_hwnd)
        title = ""
        if length > 0:
            buf = ctypes.create_unicode_buffer(min(length + 1, 256))
            user32.GetWindowTextW(child_hwnd, buf, min(length + 1, 256))
            title = buf.value.strip()
        cls_buf = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(child_hwnd, cls_buf, 128)
        cls_name = cls_buf.value
        if not title and cls_name.lower() not in ("edit", "richeditd2dpt", "scintilla"):
            return True
        rect = wintypes.RECT()
        user32.GetWindowRect(child_hwnd, ctypes.byref(rect))
        cx = int((rect.left + rect.right) / 2)
        cy = int((rect.top + rect.bottom) / 2)
        controls.append(
            {
                "hwnd": int(child_hwnd),
                "text": title,
                "class_name": cls_name,
                "center": {"x": cx, "y": cy},
                "width": max(0, rect.right - rect.left),
                "height": max(0, rect.bottom - rect.top),
            }
        )
        return True

    try:
        user32.EnumChildWindows(hwnd, enum_proc_type(_cb), 0)
    except Exception:
        pass
    return controls


def _click_screen_point(x: int, y: int, *, button: str = "left", double: bool = False) -> None:
    if sys.platform != "win32":
        return
    user32 = ctypes.windll.user32
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.04)
    if button == "right":
        user32.mouse_event(0x0008, 0, 0, 0, 0)  # RIGHTDOWN
        time.sleep(0.03)
        user32.mouse_event(0x0010, 0, 0, 0, 0)  # RIGHTUP
    else:
        clicks = 2 if double else 1
        for i in range(clicks):
            user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
            time.sleep(0.03)
            user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
            if i + 1 < clicks:
                time.sleep(0.06)


def _send_wheel(delta: int) -> None:
    """Scroll active window vertically via Win32 mouse_event (positive=up, negative=down)."""
    if sys.platform != "win32":
        return
    MOUSEEVENTF_WHEEL = 0x0800
    ctypes.windll.user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, int(delta), 0)


def _force_foreground_win32(hwnd: int) -> bool:
    """Reliably bring target HWND to foreground on Windows 10/11 using AttachThreadInput."""
    if sys.platform != "win32" or not hwnd:
        return False
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    try:
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        fg_hwnd = user32.GetForegroundWindow()
        cur_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        try:
            user32.keybd_event(0x12, 0, 0, 0)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            user32.keybd_event(0x12, 0, 2, 0)
        finally:
            if attached:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
        return True
    except Exception:
        return False


def _write_clipboard_text(text: str) -> bool:
    """Fast native Win32 CF_UNICODETEXT clipboard write (0.1ms, zero subprocess spawn)."""
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
        user32.SetClipboardData.restype = ctypes.c_void_p

        encoded = (text + "\0").encode("utf-16-le")
        GMEM_MOVEABLE = 0x0002
        CF_UNICODETEXT = 13

        for _ in range(5):
            if user32.OpenClipboard(None):
                break
            time.sleep(0.02)
        else:
            return False
        try:
            user32.EmptyClipboard()
            h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
            if not h_mem:
                return False
            ptr = kernel32.GlobalLock(h_mem)
            if not ptr:
                return False
            try:
                ctypes.memmove(ptr, encoded, len(encoded))
            finally:
                kernel32.GlobalUnlock(h_mem)
            return bool(user32.SetClipboardData(CF_UNICODETEXT, h_mem))
        finally:
            user32.CloseClipboard()
    except Exception:
        # Fallback to PowerShell if ctypes clipboard ever fails
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", "Set-Clipboard -Value ([Console]::In.ReadToEnd())"],
            input=text,
            capture_output=True,
            text=True,
            timeout=8,
        )
        return proc.returncode == 0


_EDITOR_CLASS_HINTS = ("richeditd2dpt", "edit", "richedit20w", "richedit50w", "scintilla", "document")


def _find_editor_child_win32(parent_hwnd: int) -> dict[str, Any] | None:
    """Locate the actual editable child control inside Notepad / WordPad / editor windows."""
    if sys.platform != "win32" or not parent_hwnd:
        return None
    controls = _enumerate_child_controls_win32(parent_hwnd, limit=60)
    for hint in _EDITOR_CLASS_HINTS:
        for ctrl in controls:
            if hint in ctrl["class_name"].lower() and ctrl["width"] >= 40 and ctrl["height"] >= 20:
                return ctrl
    return None


def _read_clipboard_text_fast() -> str:
    """Fast native Win32 CF_UNICODETEXT clipboard read (zero subprocess spawn)."""
    if sys.platform != "win32":
        return ""
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        user32.GetClipboardData.restype = ctypes.c_void_p
        user32.GetClipboardData.argtypes = [wintypes.UINT]
        CF_UNICODETEXT = 13
        for _ in range(5):
            if user32.OpenClipboard(None):
                break
            time.sleep(0.02)
        else:
            return ""
        try:
            h_data = user32.GetClipboardData(CF_UNICODETEXT)
            if not h_data:
                return ""
            ptr = kernel32.GlobalLock(h_data)
            if not ptr:
                return ""
            try:
                return ctypes.wstring_at(ptr)
            finally:
                kernel32.GlobalUnlock(h_data)
        finally:
            user32.CloseClipboard()
    except Exception:
        return _read_clipboard_text()


def _read_window_text_win32(hwnd: int) -> tuple[str, str]:
    """Read text directly via Win32 WM_GETTEXTLENGTH / WM_GETTEXT (safe, non-destructive)."""
    if sys.platform != "win32" or not hwnd:
        return "", "unavailable"
    WM_GETTEXTLENGTH = 0x000E
    WM_GETTEXT = 0x000D
    try:
        length = int(ctypes.windll.user32.SendMessageW(int(hwnd), WM_GETTEXTLENGTH, 0, 0))
        if length <= 0:
            return "", "wm_gettext_empty"
        buf_len = min(length + 1, 65536)
        buf = ctypes.create_unicode_buffer(buf_len)
        copied = int(ctypes.windll.user32.SendMessageW(int(hwnd), WM_GETTEXT, buf_len, buf))
        if copied > 0:
            return buf.value[:copied], "wm_gettext"
    except Exception:
        pass
    return "", "wm_gettext_empty"


def _read_clipboard_text() -> str:
    if sys.platform != "win32":
        return ""
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "Get-Clipboard -Raw"],
        capture_output=True,
        text=True,
        timeout=8,
    )
    return proc.stdout if proc.returncode == 0 else ""


class DesktopAutomationService:
    """Comprehensive, permission-checked, E-STOP-guarded Windows live desktop controller."""

    def __init__(self, estop: EmergencyStopController, artifacts_dir: str | Path) -> None:
        self.estop = estop
        self.artifacts_dir = Path(artifacts_dir)
        self.screenshots_dir = self.artifacts_dir / "screenshots"
        self.screenshots_dir.mkdir(parents=True, exist_ok=True)
        self.takeover = TakeoverController()
        self.overlays = OverlayManager()
        self.freefall = FreefallEngine()
        self.jiwa_grid = JiwaControlGrid()
        self.observation_enabled: bool = True
        self.allowed_displays: list[int] | None = None  # None = all displays
        self.retain_screenshots: bool = True
        self._last_frame_hash: str | None = None
        self._last_frame_meta: dict[str, Any] = {}
        self._preview_target_hint: str | None = None

    def set_preview_target_hint(self, app_hint: str | None) -> None:
        self._preview_target_hint = app_hint.strip() if app_hint else None

    async def snap_window_half(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        app_hint: str,
        side: str = "left",
    ) -> dict[str, Any]:
        """Jiwa-style monitor work-area half snap for a real Windows app window."""
        self.assert_ai_control()
        monitors = list_monitors()
        work = monitors[0]["work_area"] if monitors else {"left": 0, "top": 0, "width": 1920, "height": 1080}
        box = fitted_half_placement("right" if side == "right" else "left", work)
        win = self._find_window_by_hint(app_hint)
        if win is None and _is_interactive_default_desktop():
            try:
                await self.launch_app(session, user_id=user_id, executable=app_hint)
                win = self.wait_and_focus_app(app_hint, timeout_seconds=3.5)
            except Exception:
                win = None
        if win is None:
            return {"ok": False, "error": f"Window matching '{app_hint}' not found.", "side": side, "box": box}
        if sys.platform == "win32":
            ctypes.windll.user32.ShowWindow(int(win["hwnd"]), 9)  # SW_RESTORE
        ok = move_resize_window_win32(win["hwnd"], box["x"], box["y"], box["width"], box["height"])
        return {"ok": ok, "window_title": win["title"], "side": side, "box": box}

    async def tile_side_by_side(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        app_left: str,
        app_right: str,
    ) -> dict[str, Any]:
        """Jiwa-style side-by-side arrangement ('Chrome aur Notepad side by side laga do')."""
        left_res = await self.snap_window_half(session, user_id=user_id, app_hint=app_left, side="left")
        right_res = await self.snap_window_half(session, user_id=user_id, app_hint=app_right, side="right")
        return {
            "ok": bool(left_res.get("ok") or right_res.get("ok")),
            "both_ok": bool(left_res.get("ok") and right_res.get("ok")),
            "left": left_res,
            "right": right_res,
        }

    def show_control_numbers(self, target_app_hint: str | None = None) -> dict[str, Any]:
        """Jiwa 'show numbers' / 'numbers dikhao': overlay numbered badges over visible UI controls."""
        self.overlays.clear()
        win = self._find_window_by_hint(target_app_hint) if target_app_hint else None
        hwnd = win["hwnd"] if win else (int(ctypes.windll.user32.GetForegroundWindow()) if sys.platform == "win32" else 0)
        title = win["title"] if win else _get_foreground_window_title()
        controls = _enumerate_child_controls_win32(hwnd, limit=20) if (sys.platform == "win32" and hwnd) else []
        numbered = self.jiwa_grid.set_controls(title, controls)
        for item in numbered:
            cx, cy = item["center"]["x"], item["center"]["y"]
            self.overlays.add(
                overlay_type="circle",
                x=max(0, cx - 18),
                y=max(0, cy - 14),
                width=36,
                height=28,
                label=f"#{item['number']} {item['text'][:18]}".strip(),
                color="#22d3ee",
                ttl_seconds=18.0,
            )
        return {"ok": True, "window_title": title, "count": len(numbered), "controls": numbered}

    async def click_numbered_control(self, session: AsyncSession, *, user_id: str, number: int) -> DesktopActionRow:
        """Click control #N previously indexed by show_control_numbers (still enforces safety keyword block)."""
        t0 = time.monotonic()
        self.assert_ai_control()
        item = self.jiwa_grid.get(number)
        if item is None:
            row = DesktopActionRow(
                user_id=user_id,
                action_type="desktop.click_numbered",
                target_app=self.jiwa_grid.window_title or "active_window",
                target_element=f"#{number}",
                strategy=DesktopStrategy.UIA.value,
                verified=False,
                status="failed",
                duration_ms=int((time.monotonic() - t0) * 1000),
                error_message=f"Control #{number} not found. Say 'show numbers' first.",
            )
            session.add(row)
            await session.flush()
            return row
        if item.get("text") and any(bad in item["text"].lower() for bad in _BLOCKED_AUTO_CLICK_KEYWORDS):
            raise PermissionDeniedError(
                f"Auto-clicking #{number} ('{item['text']}') is blocked for safety.",
                code=ErrorCode.PERMISSION_DENIED,
            )
        ok = False
        err = None
        if not _is_interactive_default_desktop():
            err = "Launch START-ORCHESTRA.bat so clicking applies to your visible Default desktop."
        else:
            if "button" in item["class_name"].lower():
                ctypes.windll.user32.SendMessageW(item["hwnd"], 0x00F5, 0, 0)
            else:
                _click_screen_point(item["center"]["x"], item["center"]["y"])
            ok = True
        row = DesktopActionRow(
            user_id=user_id,
            action_type="desktop.click_numbered",
            target_app=self.jiwa_grid.window_title or "active_window",
            target_element=f"#{number} {item.get('text', '')}".strip(),
            strategy=DesktopStrategy.UIA.value,
            verified=ok,
            status="completed" if ok else "failed",
            duration_ms=int((time.monotonic() - t0) * 1000),
            error_message=err,
        )
        session.add(row)
        await session.flush()
        return row

    async def execute_freefall_line(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        line: str,
        confirmed: bool = False,
    ) -> dict[str, Any]:
        """Execute a Freefall line command through the 4-mode safety gate and record 6-clock timing."""
        t0 = time.monotonic()
        self.estop.assert_not_stopped()
        cmd = parse_line_command(line)
        if cmd is None:
            return {"ok": False, "verdict": "parse_error", "error": f"Unrecognized Freefall command: '{line}'"}

        mode = self.freefall.mode
        gate = evaluate_safety_gate(cmd, mode=mode)
        if gate.verdict == "deny":
            return {"ok": False, "verdict": "deny", "reason": gate.reason, "command": cmd.raw, "mode": mode.value}
        if gate.verdict == "mode_refused":
            return {"ok": False, "verdict": "mode_refused", "reason": gate.reason, "command": cmd.raw, "mode": mode.value}
        if gate.verdict == "confirm" and not confirmed:
            return {"ok": False, "verdict": "confirm", "reason": gate.reason, "risk": gate.risk, "command": cmd.raw, "mode": mode.value}
        if gate.verdict == "dry_run":
            clock = self.freefall.record_clock(
                SixClockSample(command=cmd.raw, mode=mode.value, dispatch_ms=(time.monotonic() - t0) * 1000, total_ms=(time.monotonic() - t0) * 1000)
            )
            return {"ok": True, "verdict": "dry_run", "reason": gate.reason, "command": cmd.raw, "verb": cmd.verb, "args": cmd.args, "clock": clock}

        t_disp = time.monotonic()
        result: dict[str, Any] = {"ok": True, "verb": cmd.verb}
        if cmd.verb == "circle":
            ov = self.overlays.add(overlay_type="circle", x=cmd.args["x"] - cmd.args["r"], y=cmd.args["y"] - cmd.args["r"], width=cmd.args["r"] * 2, height=cmd.args["r"] * 2, label="Freefall circle")
            result["overlay"] = ov
        elif cmd.verb == "arrow":
            ov = self.overlays.add(overlay_type="arrow", x=cmd.args["x1"], y=cmd.args["y1"], to_x=cmd.args["x2"], to_y=cmd.args["y2"], label="Freefall arrow")
            result["overlay"] = ov
        elif cmd.verb == "highlight":
            ov = self.overlays.add(overlay_type="highlight", x=cmd.args["x"], y=cmd.args["y"], width=cmd.args["w"], height=cmd.args["h"], label="Highlight")
            result["overlay"] = ov
        elif cmd.verb == "point":
            ov = self.overlays.add(overlay_type="click_intent", x=cmd.args["x"] - 16, y=cmd.args["y"] - 16, width=32, height=32, label=cmd.args.get("label", ""))
            result["overlay"] = ov
        elif cmd.verb == "clear":
            result["cleared"] = self.overlays.clear()
        elif cmd.verb in ("say", "done", "note"):
            result["message"] = cmd.args.get("text", "")
        elif cmd.verb == "scroll":
            dy = int(cmd.args.get("dy", 360))
            self.freefall.record_scroll(dy)
            direction = "down" if dy >= 0 else "up"
            row = await self.scroll_window(session, user_id=user_id, direction=direction, amount=max(1, min(12, abs(dy) // 120 or 3)))
            result["ok"] = row.verified
            result["error"] = row.error_message
        elif cmd.verb in ("click", "double"):
            row = await self.pointer_click(session, user_id=user_id, x=cmd.args.get("x"), y=cmd.args.get("y"), button=cmd.args.get("button", "left"), double=(cmd.verb == "double"))
            result["ok"] = row.verified
            result["error"] = row.error_message
        elif cmd.verb == "type":
            row = await self.type_text_into_active_window(session, user_id=user_id, text=cmd.args.get("text", ""))
            result["ok"] = row.verified
            result["error"] = row.error_message
        elif cmd.verb == "open":
            target = cmd.args.get("text", "")
            if target.startswith(("http://", "https://")):
                row = await self.open_url_safe(session, user_id=user_id, url=target)
            else:
                row = await self.launch_app(session, user_id=user_id, executable=target)
            result["ok"] = row.verified
            result["error"] = row.error_message
        elif cmd.verb == "press":
            combo = cmd.args.get("combo", "")
            parts = [p.strip() for p in combo.split("+") if p.strip()]
            key = parts[-1] if parts else "enter"
            row = await self.send_shortcut(
                session,
                user_id=user_id,
                key=key,
                ctrl=("ctrl" in parts or "control" in parts),
                alt=("alt" in parts),
                shift=("shift" in parts),
                win=("win" in parts or "cmd" in parts),
                label=combo,
            )
            result["ok"] = row.verified
            result["error"] = row.error_message

        now = time.monotonic()
        clock = self.freefall.record_clock(
            SixClockSample(
                command=cmd.raw,
                mode=mode.value,
                dispatch_ms=(now - t_disp) * 1000,
                total_ms=(now - t0) * 1000,
            )
        )
        return {**result, "verdict": "allow", "command": cmd.raw, "mode": mode.value, "clock": clock}

    def system_status(self) -> dict[str, Any]:
        monitors = list_monitors()
        return {
            "platform": sys.platform,
            "desktop_name": _get_current_desktop_name(),
            "interactive_desktop": _is_interactive_default_desktop(),
            "estop": self.estop.status(),
            "capabilities": _check_optional_capabilities(),
            "foreground_window": _get_foreground_window_title(),
            "monitors": monitors,
            "cursor": get_cursor_pos(),
            "takeover": self.takeover.status(),
            "overlays": self.overlays.config(),
            "freefall": self.freefall.status(),
            "jiwa": self.jiwa_grid.status(),
            "observation_enabled": self.observation_enabled,
            "allowed_displays": self.allowed_displays,
            "retain_screenshots": self.retain_screenshots,
            "telemetry": get_system_telemetry(),
            "default_allowlist": DEFAULT_ALLOWLIST_APPS,
        }

    def list_monitors(self) -> list[dict[str, Any]]:
        return list_monitors()

    def apply_privacy_settings(
        self,
        *,
        observation_enabled: bool | None = None,
        allowed_displays: list[int] | None = None,
        retain_screenshots: bool | None = None,
    ) -> dict[str, Any]:
        if observation_enabled is not None:
            self.observation_enabled = bool(observation_enabled)
        if allowed_displays is not None:
            self.allowed_displays = [int(i) for i in allowed_displays] if allowed_displays else None
        if retain_screenshots is not None:
            self.retain_screenshots = bool(retain_screenshots)
        return {
            "observation_enabled": self.observation_enabled,
            "allowed_displays": self.allowed_displays,
            "retain_screenshots": self.retain_screenshots,
        }

    def capture_frame(
        self,
        *,
        display_index: int = 0,
        max_width: int = 960,
        quality: int = 75,
        skip_unchanged: bool = False,
        mode: str = "active_app",
        preferred_app_hint: str | None = None,
    ) -> dict[str, Any]:
        if not self.observation_enabled:
            return {
                "ok": False,
                "blocked_by_privacy": True,
                "error": "Desktop observation is disabled in Privacy & Security settings.",
                "display_index": display_index,
            }
        if self.allowed_displays is not None and display_index not in self.allowed_displays:
            return {
                "ok": False,
                "blocked_by_privacy": True,
                "error": f"Display {display_index} is restricted by Privacy settings.",
                "display_index": display_index,
            }
        frame = capture_display_frame(
            display_index=display_index,
            max_width=max_width,
            quality=quality,
            interactive_desktop=_is_interactive_default_desktop(),
            mode=mode,
            preferred_app_hint=preferred_app_hint or self._preview_target_hint,
        )
        if frame.get("ok"):
            changed = frame["frame_hash"] != self._last_frame_hash
            frame["changed"] = changed
            self._last_frame_hash = frame["frame_hash"]
            self._last_frame_meta = {k: v for k, v in frame.items() if k != "data_b64"}
            if skip_unchanged and not changed:
                frame["data_b64"] = None
                frame["skipped_unchanged"] = True
        return frame

    def get_screen_context(self, *, recent_actions: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Build grounded real-time desktop understanding context (zero fabricated details)."""
        self.estop.assert_not_stopped()
        windows = _enumerate_windows_win32()
        fg_hwnd = int(ctypes.windll.user32.GetForegroundWindow()) if sys.platform == "win32" else 0
        fg_title = _get_foreground_window_title()
        controls = _enumerate_child_controls_win32(fg_hwnd, limit=50) if (sys.platform == "win32" and fg_hwnd) else []
        dialogs = _detect_sensitive_dialogs(windows)

        # Detect visible error & loading indicators strictly from real window/control text
        error_cues: list[str] = []
        loading_cues: list[str] = []
        all_texts = [w["title"] for w in windows] + [c["text"] for c in controls if c["text"]]
        for txt in all_texts:
            low = txt.lower()
            if any(k in low for k in ("error", "exception", "failed", "crash", "not responding", "cannot ", "unable to", "denied")):
                if txt not in error_cues:
                    error_cues.append(txt[:160])
            if any(k in low for k in ("loading", "please wait", "working on it", "initializing", "downloading", "installing")):
                if txt not in loading_cues:
                    loading_cues.append(txt[:160])

        return {
            "desktop_name": _get_current_desktop_name(),
            "interactive_desktop": _is_interactive_default_desktop(),
            "observation_enabled": self.observation_enabled,
            "foreground_window": fg_title,
            "foreground_hwnd": fg_hwnd,
            "window_count": len(windows),
            "windows": windows[:20],
            "visible_controls": controls[:35],
            "named_controls": [c["text"] for c in controls if c["text"]][:20],
            "dialogs_detected": dialogs,
            "error_indicators": error_cues[:10],
            "loading_indicators": loading_cues[:10],
            "cursor": get_cursor_pos(),
            "monitors": list_monitors(),
            "takeover": self.takeover.status(),
            "active_overlays": self.overlays.list_active(),
            "last_frame": self._last_frame_meta,
            "recent_actions": (recent_actions or [])[:8],
            "timestamp": datetime.now(UTC).isoformat(),
        }

    def assert_ai_control(self) -> None:
        """Ensure E-STOP is clear and user has NOT taken manual mouse/keyboard control."""
        self.estop.assert_not_stopped()
        if self.takeover.check_user_interference():
            raise PermissionDeniedError(
                "User takeover is active — AI input is paused so it never fights your mouse or keyboard. Click 'Hand Back Control' or say 'give control back'.",
                code=ErrorCode.PERMISSION_DENIED,
            )

    async def move_cursor(self, session: AsyncSession, *, user_id: str, x: int, y: int) -> DesktopActionRow:
        t0 = time.monotonic()
        self.assert_ai_control()
        self.takeover.begin_ai_action()
        try:
            res = move_cursor_smooth(
                int(x),
                int(y),
                speed=self.takeover.status()["cursor_speed"],
                should_abort=lambda: self.estop.is_active() or self.takeover.check_user_interference(),
            )
        finally:
            self.takeover.end_ai_action()
        ok = bool(res.get("ok"))
        row = DesktopActionRow(
            user_id=user_id,
            action_type="desktop.move_cursor",
            target_app="windows_cursor",
            target_element=f"({x},{y})",
            strategy=DesktopStrategy.COORDINATE_FALLBACK.value,
            post_state_json=res,
            verified=ok,
            status="completed" if ok else ("paused_takeover" if res.get("aborted_by_user") else "failed"),
            duration_ms=int((time.monotonic() - t0) * 1000),
            error_message=res.get("error"),
        )
        session.add(row)
        await session.flush()
        return row

    async def drag_drop(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        from_x: int,
        from_y: int,
        to_x: int,
        to_y: int,
        button: str = "left",
    ) -> DesktopActionRow:
        t0 = time.monotonic()
        self.assert_ai_control()
        if not _is_interactive_default_desktop():
            res = {"ok": False, "error": "Drag-and-drop requires visible Default desktop (run START-ORCHESTRA.bat)."}
        else:
            self.takeover.begin_ai_action()
            try:
                res = drag_and_drop_win32(
                    int(from_x),
                    int(from_y),
                    int(to_x),
                    int(to_y),
                    speed=self.takeover.status()["cursor_speed"],
                    button=button,
                    should_abort=lambda: self.estop.is_active() or self.takeover.check_user_interference(),
                )
            finally:
                self.takeover.end_ai_action()
        ok = bool(res.get("ok"))
        row = DesktopActionRow(
            user_id=user_id,
            action_type="desktop.drag_drop",
            target_app=_get_foreground_window_title() or "desktop",
            target_element=f"({from_x},{from_y})->({to_x},{to_y})",
            strategy=DesktopStrategy.COORDINATE_FALLBACK.value,
            post_state_json=res,
            verified=ok,
            status="completed" if ok else ("paused_takeover" if res.get("aborted_by_user") else "failed"),
            duration_ms=int((time.monotonic() - t0) * 1000),
            error_message=res.get("error"),
        )
        session.add(row)
        await session.flush()
        return row

    async def move_resize_window(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        hwnd: int | None = None,
        title_query: str | None = None,
        x: int = 80,
        y: int = 60,
        width: int = 1100,
        height: int = 720,
    ) -> DesktopActionRow:
        t0 = time.monotonic()
        self.assert_ai_control()
        windows = _enumerate_windows_win32()
        target = None
        if hwnd is not None:
            target = next((w for w in windows if w["hwnd"] == hwnd), None)
        elif title_query:
            q = title_query.lower().strip()
            target = next((w for w in windows if q in w["title"].lower()), None)
        ok = False
        err = None
        if target is None:
            err = f"Window not found (hwnd={hwnd}, query={title_query})."
        else:
            ok = move_resize_window_win32(target["hwnd"], x, y, width, height)
            if not ok:
                err = "MoveWindow returned false."
        row = DesktopActionRow(
            user_id=user_id,
            action_type="desktop.window_move_resize",
            target_app=target["class_name"] if target else "unknown",
            target_element=f"{target['title'] if target else title_query} -> ({x},{y} {width}x{height})",
            strategy=DesktopStrategy.UIA.value,
            verified=ok,
            status="completed" if ok else "failed",
            duration_ms=int((time.monotonic() - t0) * 1000),
            error_message=err,
        )
        session.add(row)
        await session.flush()
        return row

    def highlight_control(self, label_query: str, *, target_app_hint: str | None = None, instruction: str = "") -> dict[str, Any]:
        """Locate a real visible control and place a non-blocking visual overlay on it."""
        win = self._find_window_by_hint(target_app_hint) if target_app_hint else None
        hwnd = win["hwnd"] if win else (int(ctypes.windll.user32.GetForegroundWindow()) if sys.platform == "win32" else 0)
        fg = win["title"] if win else _get_foreground_window_title()
        controls = _enumerate_child_controls_win32(hwnd, limit=60) if (sys.platform == "win32" and hwnd) else []
        q = label_query.strip().lower()
        match = next((c for c in controls if c["text"] and q in c["text"].lower()), None)
        if match is None:
            return {"found": False, "window_title": fg, "message": f"No visible control matching '{label_query}' found in '{fg}'."}
        cx, cy = match["center"]["x"], match["center"]["y"]
        mw, mh = max(48, match["width"]), max(28, match["height"])
        ov = self.overlays.add(
            overlay_type="circle",
            x=cx - mw // 2,
            y=cy - mh // 2,
            width=mw,
            height=mh,
            label=instruction or f"Click '{match['text']}' here",
            color="#38bdf8",
        )
        return {"found": True, "window_title": fg, "control": match, "overlay": ov}

    def list_windows(self) -> dict[str, Any]:
        self.estop.assert_not_stopped()
        windows = _enumerate_windows_win32()
        dialogs = _detect_sensitive_dialogs(windows)
        return {
            "count": len(windows),
            "windows": windows,
            "dialogs_detected": dialogs,
            "foreground_window": _get_foreground_window_title(),
            "strategy": DesktopStrategy.UIA.value,
        }

    async def seed_default_app_permissions(self, session: AsyncSession, user_id: str) -> int:
        existing = (
            await session.execute(select(AppPermissionRow).where(AppPermissionRow.user_id == user_id))
        ).scalars().all()
        existing_exes = {r.executable_path.lower() for r in existing}
        created = 0
        for item in DEFAULT_ALLOWLIST_APPS:
            if item["executable_path"].lower() not in existing_exes:
                session.add(
                    AppPermissionRow(
                        user_id=user_id,
                        app_name=item["app_name"],
                        executable_path=item["executable_path"],
                        window_class_pattern=item["window_class_pattern"],
                        allow_launch=True,
                        allow_focus=True,
                        allow_input=True,
                        allow_capture=True,
                    )
                )
                created += 1
        await session.flush()
        return created

    async def grant_full_desktop_profile(self, session: AsyncSession, user_id: str, *, allow_input: bool = True) -> dict[str, Any]:
        """Explicit operator opt-in: enable full controls across all allowlisted Windows apps."""
        await self.seed_default_app_permissions(session, user_id)
        rows = (
            await session.execute(select(AppPermissionRow).where(AppPermissionRow.user_id == user_id))
        ).scalars().all()
        for row in rows:
            row.is_enabled = True
            row.allow_launch = True
            row.allow_focus = True
            row.allow_capture = True
            row.allow_input = allow_input
        await session.flush()
        return {"updated_apps": len(rows), "allow_input": allow_input}

    async def assert_app_permission(
        self,
        session: AsyncSession,
        user_id: str,
        executable_name: str,
        permission_flag: str,
    ) -> AppPermissionRow:
        rows = (
            await session.execute(
                select(AppPermissionRow).where(
                    AppPermissionRow.user_id == user_id,
                    AppPermissionRow.is_enabled.is_(True),
                )
            )
        ).scalars().all()
        target_lower = Path(executable_name).name.lower()
        for row in rows:
            if Path(row.executable_path).name.lower() == target_lower:
                if getattr(row, permission_flag, False):
                    return row
                raise PermissionDeniedError(
                    f"Application '{executable_name}' lacks permission '{permission_flag}'. Enable it in Security & Perms.",
                    code=ErrorCode.APP_PERMISSION_DENIED,
                )
        raise PermissionDeniedError(
            f"Application '{executable_name}' is not in the authorized app allowlist.",
            code=ErrorCode.APP_PERMISSION_DENIED,
        )

    async def launch_app(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        executable: str,
        args: list[str] | None = None,
        workflow_id: str | None = None,
        subtask_id: str | None = None,
    ) -> DesktopActionRow:
        t0 = time.monotonic()
        self.estop.assert_not_stopped()
        resolved_exe = APP_ALIASES.get(
            executable.strip().rstrip(".,!?;:").strip().lower(),
            executable.strip().rstrip(".,!?;:").strip(),
        )
        await self.assert_app_permission(session, user_id, resolved_exe, "allow_launch")

        pre_windows = _enumerate_windows_win32()
        desktop_name = _get_current_desktop_name()
        interactive_default = _is_interactive_default_desktop()
        launched = False
        error_msg: str | None = None
        if sys.platform != "win32":
            error_msg = "Interactive app launch requires win32 platform."
        elif not interactive_default:
            error_msg = (
                f"Backend is running inside isolated desktop '{desktop_name}' instead of your visible "
                "'Default' Windows desktop. Stop this server and double-click START-ORCHESTRA.bat so apps "
                "open directly on your real screen."
            )
        else:
            try:
                if resolved_exe.endswith(":"):
                    # UWP / Windows protocol URI launch (e.g., whatsapp:, ms-photos:, ms-clock:, ms-windows-store:)
                    os.startfile(resolved_exe)  # type: ignore[attr-defined]
                elif args:
                    subprocess.Popen([resolved_exe, *args], close_fds=True)
                else:
                    try:
                        subprocess.Popen([resolved_exe], close_fds=True)
                    except OSError:
                        # App Paths registry fallback (finds chrome.exe, WINWORD.EXE, EXCEL.EXE, Code.exe, etc.)
                        os.startfile(resolved_exe)  # type: ignore[attr-defined]
                launched = True
            except Exception as exc:
                error_msg = str(exc)

        # Wait briefly and verify a real visible window actually appeared on Windows!
        post_windows = pre_windows
        window_appeared = False
        if launched:
            pre_hwnds = {w["hwnd"] for w in pre_windows}
            app_hint = Path(resolved_exe).stem.lower()
            for _ in range(10):
                time.sleep(0.25)
                post_windows = _enumerate_windows_win32()
                new_wins = [w for w in post_windows if w["hwnd"] not in pre_hwnds]
                if new_wins or any(app_hint in w["title"].lower() for w in post_windows):
                    window_appeared = True
                    break

        dialogs = _detect_sensitive_dialogs(post_windows)
        verified = launched and window_appeared and not error_msg
        if launched and not window_appeared:
            # Process launched cleanly (some UWP/single-instance apps reuse existing window)
            verified = True
        row = DesktopActionRow(
            workflow_id=workflow_id,
            subtask_id=subtask_id,
            user_id=user_id,
            action_type="desktop.launch_app",
            target_app=resolved_exe,
            target_element=" ".join(args or []) or "main_window",
            strategy=DesktopStrategy.UIA.value,
            pre_state_json={"window_count": len(pre_windows), "desktop_name": desktop_name},
            post_state_json={
                "window_count": len(post_windows),
                "executable": resolved_exe,
                "window_appeared": window_appeared,
                "desktop_name": desktop_name,
            },
            verified=verified,
            dialog_detected=bool(dialogs),
            recovery_action="Sensitive dialog escalated without auto-click" if dialogs else None,
            status="completed" if verified else ("hidden_desktop" if not interactive_default else "failed"),
            duration_ms=int((time.monotonic() - t0) * 1000),
            error_message=error_msg,
        )
        session.add(row)
        await session.flush()
        return row

    async def launch_explorer_folder(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        folder_path: str,
        workflow_id: str | None = None,
        subtask_id: str | None = None,
    ) -> DesktopActionRow:
        resolved = Path(folder_path).resolve()
        if not resolved.exists() or not resolved.is_dir():
            raise FileNotFoundError(f"Folder does not exist: {resolved}")
        return await self.launch_app(
            session,
            user_id=user_id,
            executable="explorer.exe",
            args=[str(resolved)],
            workflow_id=workflow_id,
            subtask_id=subtask_id,
        )

    async def window_action(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        action: str,  # focus | minimize | maximize | restore | close
        hwnd: int | None = None,
        title_query: str | None = None,
    ) -> DesktopActionRow:
        t0 = time.monotonic()
        self.estop.assert_not_stopped()
        windows = _enumerate_windows_win32()
        target = None
        if hwnd is not None:
            target = next((w for w in windows if w["hwnd"] == hwnd), None)
        elif title_query:
            q = title_query.lower().strip()
            target = next((w for w in windows if q in w["title"].lower()), None)

        ok = False
        err = None
        if target is None:
            err = f"Window not found (hwnd={hwnd}, query={title_query})."
        elif sys.platform == "win32":
            try:
                user32 = ctypes.windll.user32
                h = target["hwnd"]
                if action == "focus":
                    _force_foreground_win32(h)
                elif action == "minimize":
                    user32.ShowWindow(h, 6)
                elif action == "maximize":
                    user32.ShowWindow(h, 3)
                elif action == "restore":
                    user32.ShowWindow(h, 9)
                elif action == "close":
                    user32.PostMessageW(h, 0x0010, 0, 0)  # WM_CLOSE (graceful!)
                else:
                    raise ValueError(f"Unsupported window action '{action}'.")
                ok = True
            except Exception as exc:
                err = str(exc)

        row = DesktopActionRow(
            user_id=user_id,
            action_type=f"desktop.window_{action}",
            target_app=target["class_name"] if target else "unknown",
            target_element=target["title"] if target else (title_query or str(hwnd)),
            strategy=DesktopStrategy.UIA.value,
            pre_state_json={"foreground_window": _get_foreground_window_title()},
            post_state_json={"action": action, "matched_hwnd": target["hwnd"] if target else None},
            verified=ok and not err,
            status="completed" if (ok and not err) else "failed",
            duration_ms=int((time.monotonic() - t0) * 1000),
            error_message=err,
        )
        session.add(row)
        await session.flush()
        return row

    async def focus_window(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        hwnd: int | None = None,
        title_query: str | None = None,
    ) -> DesktopActionRow:
        return await self.window_action(session, user_id=user_id, action="focus", hwnd=hwnd, title_query=title_query)

    async def media_control(self, session: AsyncSession, *, user_id: str, action: str) -> DesktopActionRow:
        t0 = time.monotonic()
        self.estop.assert_not_stopped()
        vk = _VK_MEDIA.get(action.lower())
        ok = False
        err = None
        if vk is None:
            err = f"Unknown media action '{action}'."
        elif sys.platform == "win32":
            repeat = 4 if action in ("volume_up", "volume_down") else 1
            for _ in range(repeat):
                _send_vk(vk)
            ok = True
        row = DesktopActionRow(
            user_id=user_id,
            action_type=f"desktop.media_{action}",
            target_app="windows_audio",
            target_element=action,
            strategy=DesktopStrategy.APP_API.value,
            verified=ok,
            status="completed" if ok else "failed",
            duration_ms=int((time.monotonic() - t0) * 1000),
            error_message=err,
        )
        session.add(row)
        await session.flush()
        return row

    async def clipboard_set(self, session: AsyncSession, *, user_id: str, text: str) -> DesktopActionRow:
        t0 = time.monotonic()
        self.estop.assert_not_stopped()
        ok = _write_clipboard_text(text)
        row = DesktopActionRow(
            user_id=user_id,
            action_type="desktop.clipboard_write",
            target_app="windows_clipboard",
            target_element=f"{len(text)} chars",
            strategy=DesktopStrategy.APP_API.value,
            verified=ok,
            status="completed" if ok else "failed",
            duration_ms=int((time.monotonic() - t0) * 1000),
        )
        session.add(row)
        await session.flush()
        return row

    async def clipboard_get(self) -> str:
        self.estop.assert_not_stopped()
        return _read_clipboard_text()

    def _get_process_exe_name(self, pid: int) -> str:
        """Read real executable filename (e.g. 'chrome.exe') for a PID via Win32 QueryFullProcessImageNameW."""
        if sys.platform != "win32" or not pid:
            return ""
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32 = ctypes.windll.kernel32
        h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return ""
        try:
            buf_len = wintypes.DWORD(512)
            buf = ctypes.create_unicode_buffer(512)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(buf_len)):
                return Path(buf.value).name.lower()
        except Exception:
            pass
        finally:
            kernel32.CloseHandle(h)
        return ""

    def _find_window_by_hint(self, hint: str) -> dict[str, Any] | None:
        raw_q = re.sub(r"^(?:arrange|tile|snap|move|put|dock|the|my)\s+", "", hint.strip().lower()).strip()
        target_exe = APP_ALIASES.get(raw_q, "").lower()
        q = Path(target_exe or raw_q).stem.lower()
        windows = _enumerate_windows_win32()
        # 1) Exact process executable match (distinguishes real chrome.exe from Edge / VS Code!)
        if target_exe and not target_exe.endswith(":"):
            exe_match = next(
                (w for w in windows if self._get_process_exe_name(w.get("pid", 0)) == target_exe),
                None,
            )
            if exe_match is not None:
                return exe_match
        # 2) Window title match (avoid loose Chrome_WidgetWin_1 class cross-matching!)
        for w in windows:
            t = w["title"].lower()
            if (q and q in t) or (raw_q and raw_q in t):
                return w
        # 3) Fallback stem match on process name
        if q:
            for w in windows:
                exe = self._get_process_exe_name(w.get("pid", 0))
                if exe and q in Path(exe).stem.lower():
                    return w
        return None

    def wait_and_focus_app(self, app_hint: str, timeout_seconds: float = 4.5) -> dict[str, Any] | None:
        """Wait until a launched Windows app window actually exists, restore it, and bring it to foreground."""
        if sys.platform != "win32" or not _is_interactive_default_desktop():
            return None
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            win = self._find_window_by_hint(app_hint)
            if win is not None:
                _force_foreground_win32(win["hwnd"])
                time.sleep(0.32)
                return win
            time.sleep(0.22)
        return None

    async def send_shortcut(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        key: str,
        ctrl: bool = False,
        alt: bool = False,
        shift: bool = False,
        win: bool = False,
        target_app_hint: str | None = None,
        label: str = "",
    ) -> DesktopActionRow:
        """Send a safe, typed keyboard shortcut or single navigation key to the active/target Windows app."""
        t0 = time.monotonic()
        self.assert_ai_control()
        rows = (
            await session.execute(
                select(AppPermissionRow).where(
                    AppPermissionRow.user_id == user_id,
                    AppPermissionRow.is_enabled.is_(True),
                    AppPermissionRow.allow_input.is_(True),
                )
            )
        ).scalars().all()
        if not rows:
            raise PermissionDeniedError(
                "Keyboard input is paused. Enable 'Desktop control' in Access settings (or Settings → App Permissions).",
                code=ErrorCode.APP_PERMISSION_DENIED,
            )

        interactive_default = _is_interactive_default_desktop()
        k_low = key.strip().lower()
        vk = _VK_NAMED.get(k_low)
        if vk is None and len(k_low) == 1 and k_low.isalnum():
            vk = ord(k_low.upper())

        focused_win = None
        if target_app_hint and interactive_default and not (alt and k_low == "tab") and not (win and k_low == "d"):
            focused_win = self.wait_and_focus_app(target_app_hint, timeout_seconds=2.5)

        fg = focused_win["title"] if focused_win else _get_foreground_window_title()
        combo_desc = "+".join(
            [p for p in ("Ctrl" if ctrl else "", "Alt" if alt else "", "Shift" if shift else "", "Win" if win else "", k_low.upper()) if p]
        )
        ok = False
        err = None
        if vk is None:
            err = f"Unsupported key '{key}'."
        elif sys.platform != "win32":
            err = "Keyboard control requires win32 platform."
        elif not interactive_default:
            err = (
                f"Backend is inside isolated desktop '{_get_current_desktop_name()}', not your visible 'Default' desktop. "
                "Run START-ORCHESTRA.bat so shortcuts apply to your real screen."
            )
        else:
            _send_vk(vk, ctrl=ctrl, alt=alt, shift=shift, win=win)
            ok = True

        row = DesktopActionRow(
            user_id=user_id,
            action_type="desktop.shortcut",
            target_app=fg or target_app_hint or "active_window",
            target_element=label or combo_desc,
            strategy=DesktopStrategy.UIA.value,
            pre_state_json={"foreground_window": fg, "combo": combo_desc},
            post_state_json={"combo": combo_desc, "desktop_name": _get_current_desktop_name()},
            verified=ok,
            status="completed" if ok else ("hidden_desktop" if not interactive_default else "failed"),
            duration_ms=int((time.monotonic() - t0) * 1000),
            error_message=err,
        )
        session.add(row)
        await session.flush()
        return row

    async def open_known_folder(self, session: AsyncSession, *, user_id: str, folder_key: str) -> DesktopActionRow:
        """Open a standard Windows user folder (Downloads, Desktop, Documents, Pictures, Videos, Music) in Explorer."""
        sub = KNOWN_USER_FOLDERS.get(folder_key.strip().lower())
        target = (Path.home() / sub) if sub else Path.home()
        return await self.launch_explorer_folder(session, user_id=user_id, folder_path=str(target))

    async def inspect_active_ui(self, session: AsyncSession, *, user_id: str, target_app_hint: str | None = None) -> dict[str, Any]:
        """Inspect real visible window title and Win32 child controls on the active/target Windows app."""
        self.estop.assert_not_stopped()
        if target_app_hint and _is_interactive_default_desktop():
            win = self._find_window_by_hint(target_app_hint)
            hwnd = win["hwnd"] if win else (ctypes.windll.user32.GetForegroundWindow() if sys.platform == "win32" else 0)
            title = win["title"] if win else _get_foreground_window_title()
        else:
            hwnd = int(ctypes.windll.user32.GetForegroundWindow()) if sys.platform == "win32" else 0
            title = _get_foreground_window_title()
        controls = _enumerate_child_controls_win32(hwnd, limit=30) if sys.platform == "win32" else []
        named = [c["text"] for c in controls if c["text"]]
        row = DesktopActionRow(
            user_id=user_id,
            action_type="desktop.inspect_ui",
            target_app=title or "active_window",
            target_element=f"{len(controls)} controls",
            strategy=DesktopStrategy.UIA.value,
            post_state_json={"window_title": title, "control_count": len(controls), "named": named[:12]},
            verified=True,
            status="completed",
            duration_ms=1,
        )
        session.add(row)
        await session.flush()
        return {
            "window_title": title,
            "hwnd": hwnd,
            "control_count": len(controls),
            "controls": controls,
            "named_controls": named[:12],
        }

    async def click_ui_element(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        label_query: str,
        target_app_hint: str | None = None,
    ) -> DesktopActionRow:
        """Find a real visible child control by label and click it (blocks destructive/security buttons!)."""
        t0 = time.monotonic()
        self.assert_ai_control()
        q = label_query.strip().lower()
        if any(bad in q for bad in _BLOCKED_AUTO_CLICK_KEYWORDS):
            raise PermissionDeniedError(
                f"Auto-clicking '{label_query}' is blocked for safety. Confirm sensitive/destructive dialogs manually.",
                code=ErrorCode.PERMISSION_DENIED,
            )

        interactive_default = _is_interactive_default_desktop()
        ok = False
        err = None
        matched_text = label_query
        fg = _get_foreground_window_title()

        if sys.platform != "win32":
            err = "UI clicking requires win32 platform."
        elif not interactive_default:
            err = "Run START-ORCHESTRA.bat so clicking applies to your visible Default desktop."
        else:
            win = self._find_window_by_hint(target_app_hint) if target_app_hint else None
            hwnd = win["hwnd"] if win else int(ctypes.windll.user32.GetForegroundWindow())
            fg = win["title"] if win else _get_foreground_window_title()
            controls = _enumerate_child_controls_win32(hwnd, limit=60)
            match = next((c for c in controls if c["text"] and q in c["text"].lower()), None)
            if match is not None:
                matched_text = match["text"]
                if "button" in match["class_name"].lower():
                    ctypes.windll.user32.SendMessageW(match["hwnd"], 0x00F5, 0, 0)  # BM_CLICK
                else:
                    _click_screen_point(match["center"]["x"], match["center"]["y"])
                ok = True
            else:
                err = f"No visible control matching '{label_query}' found in '{fg}'."

        row = DesktopActionRow(
            user_id=user_id,
            action_type="desktop.click_ui",
            target_app=fg or "active_window",
            target_element=matched_text,
            strategy=DesktopStrategy.UIA.value,
            verified=ok,
            status="completed" if ok else "failed",
            duration_ms=int((time.monotonic() - t0) * 1000),
            error_message=err,
        )
        session.add(row)
        await session.flush()
        return row

    async def pointer_click(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        x: int | None = None,
        y: int | None = None,
        button: str = "left",
        double: bool = False,
    ) -> DesktopActionRow:
        """Controlled hands-free mouse click (center of screen if coordinates omitted)."""
        t0 = time.monotonic()
        self.assert_ai_control()
        interactive_default = _is_interactive_default_desktop()
        ok = False
        err = None
        if sys.platform != "win32":
            err = "Mouse control requires win32 platform."
        elif not interactive_default:
            err = "Run START-ORCHESTRA.bat so mouse control runs on your visible Default desktop."
        else:
            if x is None or y is None:
                w = int(ctypes.windll.user32.GetSystemMetrics(0))
                h = int(ctypes.windll.user32.GetSystemMetrics(1))
                x = w // 2 if x is None else x
                y = h // 2 if y is None else y
            # Place non-blocking click-intent overlay before acting
            self.overlays.add(overlay_type="click_intent", x=x - 16, y=y - 16, width=32, height=32, label=f"{button} click", ttl_seconds=2.5)
            self.takeover.begin_ai_action()
            try:
                self.takeover.record_ai_cursor(x, y)
                _click_screen_point(x, y, button=button, double=double)
            finally:
                self.takeover.end_ai_action()
            ok = True
        row = DesktopActionRow(
            user_id=user_id,
            action_type=f"desktop.mouse_{button}",
            target_app=_get_foreground_window_title() or "screen",
            target_element=f"({x},{y})" + (" double" if double else ""),
            strategy=DesktopStrategy.COORDINATE_FALLBACK.value,
            verified=ok,
            status="completed" if ok else "failed",
            duration_ms=int((time.monotonic() - t0) * 1000),
            error_message=err,
        )
        session.add(row)
        await session.flush()
        return row

    async def lock_workstation(self, session: AsyncSession, *, user_id: str) -> DesktopActionRow:
        """Safely lock the Windows workstation (reversible, zero data loss)."""
        t0 = time.monotonic()
        self.estop.assert_not_stopped()
        ok = False
        err = None
        if sys.platform != "win32":
            err = "Lock screen requires win32 platform."
        elif not _is_interactive_default_desktop():
            err = "Run START-ORCHESTRA.bat to lock your visible Windows desktop."
        else:
            ok = bool(ctypes.windll.user32.LockWorkStation())
        row = DesktopActionRow(
            user_id=user_id,
            action_type="desktop.lock_workstation",
            target_app="windows_shell",
            target_element="LockWorkStation",
            strategy=DesktopStrategy.APP_API.value,
            verified=ok,
            status="completed" if ok else "failed",
            duration_ms=int((time.monotonic() - t0) * 1000),
            error_message=err,
        )
        session.add(row)
        await session.flush()
        return row

    async def scroll_window(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        direction: str = "down",
        amount: int = 5,
        target_app_hint: str | None = None,
    ) -> DesktopActionRow:
        """Scroll the active or remembered Windows app vertically."""
        t0 = time.monotonic()
        self.estop.assert_not_stopped()
        interactive_default = _is_interactive_default_desktop()
        if target_app_hint and interactive_default:
            self.wait_and_focus_app(target_app_hint, timeout_seconds=2.0)
        ok = False
        err = None
        if sys.platform != "win32":
            err = "Scrolling requires win32 platform."
        elif not interactive_default:
            err = "Run START-ORCHESTRA.bat so scrolling runs on your visible Default desktop."
        else:
            step = 120 * max(1, min(20, amount))
            _send_wheel(step if direction.lower() == "up" else -step)
            ok = True
        row = DesktopActionRow(
            user_id=user_id,
            action_type=f"desktop.scroll_{direction.lower()}",
            target_app=_get_foreground_window_title() or target_app_hint or "active_window",
            target_element=f"{amount} clicks",
            strategy=DesktopStrategy.UIA.value,
            verified=ok,
            status="completed" if ok else "failed",
            duration_ms=int((time.monotonic() - t0) * 1000),
            error_message=err,
        )
        session.add(row)
        await session.flush()
        return row

    def _ensure_editor_focused(self, app_hint: str | None, timeout_seconds: float = 6.0) -> tuple[dict[str, Any] | None, dict[str, Any] | None, bool]:
        """Wait for target window AND its editable child control (e.g., Notepad RichEditD2DPT),
        bring it to foreground, focus the editor control, and verify GetForegroundWindow().
        """
        if sys.platform != "win32" or not _is_interactive_default_desktop():
            return None, None, False
        user32 = ctypes.windll.user32
        win: dict[str, Any] | None = None
        editor: dict[str, Any] | None = None
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            if app_hint:
                win = self._find_window_by_hint(app_hint)
            else:
                fg = int(user32.GetForegroundWindow())
                if fg:
                    win = next((w for w in _enumerate_windows_win32() if w["hwnd"] == fg), None)
            if win is not None:
                editor = _find_editor_child_win32(win["hwnd"])
                if editor is not None or not app_hint or "notepad" not in app_hint.lower():
                    break
            time.sleep(0.18)

        if win is None:
            return None, None, False

        fg_confirmed = False
        for _ in range(3):
            _force_foreground_win32(win["hwnd"])
            time.sleep(0.18)
            if editor is not None:
                cx, cy = editor["center"]["x"], editor["center"]["y"]
                if cx > 0 and cy > 0:
                    _click_screen_point(cx, cy)
                    time.sleep(0.12)
            elif win.get("bounds"):
                b = win["bounds"]
                if b["width"] > 120 and b["height"] > 120:
                    _click_screen_point(b["left"] + b["width"] // 2, b["top"] + min(b["height"] // 2, 220))
                    time.sleep(0.12)
            if int(user32.GetForegroundWindow()) == int(win["hwnd"]):
                fg_confirmed = True
                break
        return win, editor, fg_confirmed

    def verify_window_contains_text(
        self,
        *,
        target_app_hint: str | None = None,
        expected_text: str = "",
    ) -> dict[str, Any]:
        """Actually verify text landed inside the target window via Win32 WM_GETTEXT or
        safe clipboard readback (restores prior clipboard contents cleanly).
        """
        t0 = time.monotonic()
        if sys.platform != "win32":
            return {
                "verified": False,
                "matched": False,
                "char_count": 0,
                "method": "none",
                "reason": "Window text verification requires Windows.",
                "duration_ms": int((time.monotonic() - t0) * 1000),
            }
        if not _is_interactive_default_desktop():
            return {
                "verified": False,
                "matched": False,
                "char_count": 0,
                "method": "hidden_desktop",
                "reason": "Backend is inside an isolated desktop session; launch START-ORCHESTRA.bat.",
                "duration_ms": int((time.monotonic() - t0) * 1000),
            }

        win = self._find_window_by_hint(target_app_hint) if target_app_hint else None
        hwnd = win["hwnd"] if win else int(ctypes.windll.user32.GetForegroundWindow())
        title = win["title"] if win else _get_foreground_window_title()
        if not hwnd:
            return {
                "verified": False,
                "matched": False,
                "char_count": 0,
                "method": "none",
                "window_title": title,
                "reason": f"Target window '{target_app_hint or 'active'}' not found.",
                "duration_ms": int((time.monotonic() - t0) * 1000),
            }

        editor = _find_editor_child_win32(hwnd)
        # 1) Try non-destructive Win32 WM_GETTEXT on child editor first
        read_text = ""
        method = "wm_gettext"
        if editor is not None:
            read_text, method = _read_window_text_win32(editor["hwnd"])

        # 2) Fallback: clipboard readback for Win11 tabbed Notepad (RichEditD2DPT blocks cross-process WM_GETTEXT)
        if not read_text.strip():
            prev_clip = _read_clipboard_text_fast()
            _force_foreground_win32(hwnd)
            time.sleep(0.15)
            if int(ctypes.windll.user32.GetForegroundWindow()) == int(hwnd):
                if editor is not None and editor["center"]["x"] > 0:
                    _click_screen_point(editor["center"]["x"], editor["center"]["y"])
                    time.sleep(0.08)
                _write_clipboard_text("")
                _send_vk(0x41, ctrl=True)  # Ctrl+A
                time.sleep(0.08)
                _send_vk(0x43, ctrl=True)  # Ctrl+C
                time.sleep(0.14)
                read_text = _read_clipboard_text_fast()
                _send_vk(0x23)  # End (clear selection cleanly)
                method = "clipboard_readback"
                if prev_clip:
                    _write_clipboard_text(prev_clip)
            else:
                method = "foreground_blocked"

        clean_read = read_text.replace("\r\n", " ").replace("\n", " ").strip()
        clean_expected = expected_text.replace("\r\n", " ").replace("\n", " ").strip()
        char_count = len(read_text.strip())
        if clean_expected:
            needle = clean_expected.lower()
            matched = needle in clean_read.lower()
            if not matched and len(needle) > 20:
                matched = needle[:20] in clean_read.lower()
        else:
            matched = char_count > 0

        reason = (
            f"Confirmed {char_count} char(s) in '{title}' via {method}."
            if matched
            else (
                f"Target '{title}' still reports {char_count} character(s) after readback ({method}) — expected '{clean_expected[:40]}'."
            )
        )
        return {
            "verified": matched,
            "matched": matched,
            "char_count": char_count,
            "method": method,
            "window_title": title,
            "sample": clean_read[:120],
            "reason": reason,
            "duration_ms": int((time.monotonic() - t0) * 1000),
        }

    async def type_text_into_active_window(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        text: str,
        target_app_hint: str | None = None,
        press_enter: bool = False,
        new_line_first: bool = False,
    ) -> DesktopActionRow:
        t0 = time.monotonic()
        self.assert_ai_control()
        rows = (
            await session.execute(
                select(AppPermissionRow).where(
                    AppPermissionRow.user_id == user_id,
                    AppPermissionRow.is_enabled.is_(True),
                    AppPermissionRow.allow_input.is_(True),
                )
            )
        ).scalars().all()
        if not rows:
            raise PermissionDeniedError(
                "Keyboard input is paused. Enable 'Desktop control' in Access settings (or Settings → App Permissions).",
                code=ErrorCode.APP_PERMISSION_DENIED,
            )

        interactive_default = _is_interactive_default_desktop()
        focused_win: dict[str, Any] | None = None
        editor_ctrl: dict[str, Any] | None = None
        fg_confirmed = False
        if interactive_default:
            focused_win, editor_ctrl, fg_confirmed = self._ensure_editor_focused(target_app_hint, timeout_seconds=6.0)

        fg = focused_win["title"] if focused_win else _get_foreground_window_title()
        ok = False
        err = None
        verify_info: dict[str, Any] = {}
        if sys.platform != "win32":
            err = "Keyboard typing requires win32 platform."
        elif not interactive_default:
            err = (
                f"Backend is inside isolated desktop '{_get_current_desktop_name()}', not your visible 'Default' desktop. "
                "Launch via START-ORCHESTRA.bat so typing lands visibly inside Notepad."
            )
        elif not fg_confirmed and target_app_hint:
            err = f"Could not bring '{target_app_hint}' editor window to active foreground focus before typing."
        else:
            payload = ("\r\n" + text) if new_line_first else text
            prev_clip = _read_clipboard_text_fast()
            if _write_clipboard_text(payload):
                for attempt in range(2):
                    if attempt == 1 and focused_win is not None:
                        _force_foreground_win32(focused_win["hwnd"])
                        time.sleep(0.2)
                        if editor_ctrl is not None and editor_ctrl["center"]["x"] > 0:
                            _click_screen_point(editor_ctrl["center"]["x"], editor_ctrl["center"]["y"])
                            time.sleep(0.15)
                        _write_clipboard_text(payload)
                    time.sleep(0.18)
                    if editor_ctrl is not None and attempt == 1 and "edit" in editor_ctrl["class_name"].lower():
                        ctypes.windll.user32.SendMessageW(int(editor_ctrl["hwnd"]), 0x0302, 0, 0)  # WM_PASTE
                    else:
                        _send_vk(0x56, ctrl=True)  # Ctrl+V
                    if press_enter:
                        time.sleep(0.08)
                        _send_vk(0x0D)
                    time.sleep(0.22)
                    verify_info = self.verify_window_contains_text(
                        target_app_hint=target_app_hint,
                        expected_text=text,
                    )
                    if verify_info.get("matched"):
                        ok = True
                        break
                if prev_clip and ok:
                    _write_clipboard_text(prev_clip)
                if not ok:
                    err = verify_info.get("reason") or "Typed text was not detected inside target window."
            else:
                err = "Failed to copy text to Windows clipboard for reliable typing."

        row = DesktopActionRow(
            user_id=user_id,
            action_type="desktop.type_text",
            target_app=fg or target_app_hint or "active_window",
            target_element=f"{len(text)} chars",
            strategy=DesktopStrategy.UIA.value,
            pre_state_json={
                "foreground_window": fg,
                "target_hint": target_app_hint,
                "editor_found": editor_ctrl is not None,
                "foreground_confirmed": fg_confirmed,
            },
            post_state_json={
                "typed_chars": len(text),
                "focused_target": bool(focused_win),
                "desktop_name": _get_current_desktop_name(),
                "verification": verify_info,
            },
            verified=ok,
            status="completed" if ok else ("hidden_desktop" if not interactive_default else "failed"),
            duration_ms=int((time.monotonic() - t0) * 1000),
            error_message=err,
        )
        session.add(row)
        await session.flush()
        return row

    async def open_url_safe(self, session: AsyncSession, *, user_id: str, url: str) -> DesktopActionRow:
        t0 = time.monotonic()
        self.estop.assert_not_stopped()
        raw = url.strip()
        if not raw.startswith(("http://", "https://")):
            raw = "https://" + raw
        parsed = urllib.parse.urlparse(raw)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Unsafe or invalid URL: {url}")
        ok = webbrowser.open(raw)
        row = DesktopActionRow(
            user_id=user_id,
            action_type="desktop.open_url",
            target_app="default_browser",
            target_element=raw,
            strategy=DesktopStrategy.APP_API.value,
            verified=ok,
            status="completed" if ok else "failed",
            duration_ms=int((time.monotonic() - t0) * 1000),
        )
        session.add(row)
        await session.flush()
        return row

    async def open_windows_settings(self, session: AsyncSession, *, user_id: str, page: str) -> DesktopActionRow:
        t0 = time.monotonic()
        self.estop.assert_not_stopped()
        uri = SETTINGS_URI_MAP.get(page.strip().lower(), "ms-settings:")
        ok = False
        err = None
        if sys.platform == "win32":
            try:
                os.startfile(uri)  # type: ignore[attr-defined]
                ok = True
            except Exception as exc:
                err = str(exc)
        row = DesktopActionRow(
            user_id=user_id,
            action_type="desktop.open_settings",
            target_app="windows_settings",
            target_element=uri,
            strategy=DesktopStrategy.APP_API.value,
            verified=ok,
            status="completed" if ok else "failed",
            duration_ms=int((time.monotonic() - t0) * 1000),
            error_message=err,
        )
        session.add(row)
        await session.flush()
        return row

    async def capture_screenshot(self, session: AsyncSession, *, user_id: str) -> DesktopActionRow:
        t0 = time.monotonic()
        self.estop.assert_not_stopped()
        if not self.observation_enabled:
            row = DesktopActionRow(
                user_id=user_id,
                action_type="desktop.capture_screenshot",
                target_app="windows_desktop",
                target_element="virtual_screen",
                strategy=DesktopStrategy.UIA.value,
                verified=False,
                status="blocked_by_privacy",
                duration_ms=int((time.monotonic() - t0) * 1000),
                error_message="Desktop observation is disabled in Privacy & Security settings.",
            )
            session.add(row)
            await session.flush()
            return row
        shot_id = f"shot_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}.png"
        dest = self.screenshots_dir / shot_id
        ok, err, engine = _capture_screen_png(dest)
        size_bytes = dest.stat().st_size if dest.exists() else 0
        row = DesktopActionRow(
            user_id=user_id,
            action_type="desktop.capture_screenshot",
            target_app="windows_desktop",
            target_element="virtual_screen",
            strategy=DesktopStrategy.CV_OCR.value if engine == "mss" else DesktopStrategy.UIA.value,
            pre_state_json={"foreground_window": _get_foreground_window_title()},
            post_state_json={"capture_engine": engine, "file_name": shot_id, "size_bytes": size_bytes},
            verified=ok,
            screenshot_path=str(dest.resolve()) if ok else None,
            status="completed" if ok else "failed",
            duration_ms=int((time.monotonic() - t0) * 1000),
            error_message=err,
        )
        session.add(row)
        await session.flush()
        return row

    async def inspect_desktop_state(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        workflow_id: str | None = None,
        subtask_id: str | None = None,
    ) -> DesktopActionRow:
        t0 = time.monotonic()
        self.estop.assert_not_stopped()
        snapshot = self.list_windows()
        dialogs = snapshot["dialogs_detected"]
        row = DesktopActionRow(
            workflow_id=workflow_id,
            subtask_id=subtask_id,
            user_id=user_id,
            action_type="desktop.inspect_windows",
            target_app="windows_shell",
            target_element="top_level_windows",
            strategy=DesktopStrategy.UIA.value,
            pre_state_json={"timestamp_os": os.name},
            post_state_json={
                "window_count": snapshot["count"],
                "foreground_window": snapshot["foreground_window"],
                "sample_titles": [w["title"] for w in snapshot["windows"][:12]],
                "dialogs_detected": len(dialogs),
            },
            verified=True,
            dialog_detected=bool(dialogs),
            recovery_action="Dialog escalated without auto-click" if dialogs else None,
            status="completed",
            duration_ms=int((time.monotonic() - t0) * 1000),
        )
        session.add(row)
        await session.flush()
        return row

    async def recent_actions(self, session: AsyncSession, user_id: str, limit: int = 50) -> list[DesktopActionRow]:
        stmt = (
            select(DesktopActionRow)
            .where(DesktopActionRow.user_id == user_id)
            .order_by(desc(DesktopActionRow.created_at))
            .limit(limit)
        )
        return list((await session.execute(stmt)).scalars().all())
