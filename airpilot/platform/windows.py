"""Native Windows driver using Win32 SendInput, DPI awareness, WDA_EXCLUDEFROMCAPTURE, and Win32 UI tree."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import sys
import threading
import time
from typing import Any

from airpilot.core.config import APP_DIR
from airpilot.core.models import Rect, UIElement
from airpilot.platform.base import PlatformDriver

# Win32 constants
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_EXTENDEDKEY = 0x0001

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

VK_MAP: dict[str, int] = {
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "insert": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "page_up": 0x21,
    "pagedown": 0x22,
    "page_down": 0x22,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "option": 0x12,
    "shift": 0x10,
    "win": 0x5B,
    "super": 0x5B,
    "cmd": 0x11,  # Map cross-platform cmd hotkeys to ctrl on Windows
    "command": 0x11,
    "meta": 0x5B,
    "capslock": 0x14,
    "printscreen": 0x2C,
    "prtsc": 0x2C,
    "apps": 0x5D,
    "menu": 0x5D,
    "volume_mute": 0xAD,
    "mute": 0xAD,
    "volume_down": 0xAE,
    "volume_up": 0xAF,
    "next_track": 0xB0,
    "prev_track": 0xB1,
    "media_play_pause": 0xB3,
    "play_pause": 0xB3,
    "windows": 0x5B,
    "lwin": 0x5B,
    "rwin": 0x5C,
    "=": 0xBB,
    "plus": 0xBB,
    "equal": 0xBB,
    ",": 0xBC,
    "-": 0xBD,
    "minus": 0xBD,
    ".": 0xBE,
    "/": 0xBF,
    ";": 0xBA,
    "`": 0xC0,
    "[": 0xDB,
    "\\": 0xDC,
    "]": 0xDD,
    "'": 0xDE,
    **{chr(c): c - 32 for c in range(ord("a"), ord("z") + 1)},  # 'a'..'z' -> 0x41..0x5A
    **{str(d): 0x30 + d for d in range(10)},
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}

EXTENDED_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB3}

APP_ALIASES: dict[str, str] = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "firefox": "firefox",
    "notepad": "notepad",
    "calculator": "calc",
    "calc": "calc",
    "explorer": "explorer",
    "file explorer": "explorer",
    "files": "explorer",
    "terminal": "wt",
    "powershell": "powershell",
    "cmd": "cmd",
    "command prompt": "cmd",
    "settings": "ms-settings:",
    "task manager": "taskmgr",
    "paint": "mspaint",
    "vscode": "code",
    "vs code": "code",
    "visual studio code": "code",
    "word": "winword",
    "ms word": "winword",
    "excel": "excel",
    "powerpoint": "powerpnt",
    "vlc": "vlc",
    "spotify": "spotify",
    "discord": "discord",
    "whatsapp": "whatsapp:",
    "telegram": "telegram",
    "zoom": "zoom",
    "teams": "ms-teams:",
    "snipping tool": "snippingtool",
    "obs": "obs64",
    "control panel": "control",
}


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("union", _INPUT_UNION)]


def _enable_dpi_awareness() -> None:
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


def _vk_from_name(key: str) -> int | None:
    k = key.strip().lower()
    if k in VK_MAP:
        return VK_MAP[k]
    if len(k) == 1:
        # VkKeyScanW expects a single UTF-16 WCHAR (NOT int ord(k))
        vk_res = ctypes.windll.user32.VkKeyScanW(k)
        if vk_res != -1:
            return vk_res & 0xFF
    return None


class WindowsDriver(PlatformDriver):
    os_name = "windows"

    def __init__(self) -> None:
        _enable_dpi_awareness()
        self._user32 = ctypes.windll.user32
        self._kernel32 = ctypes.windll.kernel32
        self._psapi = ctypes.windll.psapi
        self._setup_signatures()
        try:
            # 1ms OS timer precision eliminates 15.6ms sleep chop during 120Hz cursor glides
            ctypes.windll.winmm.timeBeginPeriod(1)
        except Exception:
            pass

    def _setup_signatures(self) -> None:
        self._user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
        self._user32.SendInput.restype = wt.UINT
        self._user32.VkKeyScanW.argtypes = [wt.WCHAR]
        self._user32.VkKeyScanW.restype = ctypes.c_short
        self._kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
        self._kernel32.GlobalAlloc.restype = wt.HGLOBAL
        self._kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
        self._kernel32.GlobalLock.restype = ctypes.c_void_p
        self._kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
        self._user32.GetClipboardData.argtypes = [wt.UINT]
        self._user32.GetClipboardData.restype = wt.HANDLE
        self._user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
        self._user32.SetClipboardData.restype = wt.HANDLE

    def _send(self, *inputs: _INPUT) -> None:
        arr = (_INPUT * len(inputs))(*inputs)
        self._user32.SendInput(len(inputs), arr, ctypes.sizeof(_INPUT))

    def _abs_virtual(self, x: int, y: int) -> tuple[int, int]:
        vx = self._user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        vy = self._user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        vw = max(1, self._user32.GetSystemMetrics(SM_CXVIRTUALSCREEN) - 1)
        vh = max(1, self._user32.GetSystemMetrics(SM_CYVIRTUALSCREEN) - 1)
        nx = int(round((x - vx) * 65535.0 / vw))
        ny = int(round((y - vy) * 65535.0 / vh))
        return max(0, min(65535, nx)), max(0, min(65535, ny))

    def _mouse_event(self, flags: int, x: int = 0, y: int = 0, data: int = 0) -> _INPUT:
        inp = _INPUT(type=INPUT_MOUSE)
        inp.union.mi = _MOUSEINPUT(dx=x, dy=y, mouseData=data, dwFlags=flags, time=0, dwExtraInfo=None)
        return inp

    def _key_event(self, vk: int = 0, scan: int = 0, flags: int = 0) -> _INPUT:
        inp = _INPUT(type=INPUT_KEYBOARD)
        inp.union.ki = _KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=None)
        return inp

    def get_active_window(self) -> tuple[str, str, Rect | None]:
        hwnd = self._user32.GetForegroundWindow()
        if not hwnd:
            return "", "", None
        length = self._user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        self._user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()

        pid = wt.DWORD(0)
        self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        app_name = ""
        if pid.value:
            proc_handle = self._kernel32.OpenProcess(0x0400 | 0x0010, False, pid.value)
            if proc_handle:
                try:
                    exe_buf = ctypes.create_unicode_buffer(512)
                    size = wt.DWORD(512)
                    if self._kernel32.QueryFullProcessImageNameW(proc_handle, 0, exe_buf, ctypes.byref(size)):
                        app_name = os.path.basename(exe_buf.value)
                finally:
                    self._kernel32.CloseHandle(proc_handle)

        rect = wt.RECT()
        bounds = None
        if self._user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            bounds = Rect(
                x=int(rect.left),
                y=int(rect.top),
                width=max(1, int(rect.right - rect.left)),
                height=max(1, int(rect.bottom - rect.top)),
            )
        return app_name, title, bounds

    def get_cursor_pos(self) -> tuple[int, int]:
        pt = wt.POINT()
        self._user32.GetCursorPos(ctypes.byref(pt))
        return int(pt.x), int(pt.y)

    def move_to(self, x: int, y: int) -> None:
        ax, ay = self._abs_virtual(x, y)
        self._send(self._mouse_event(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, ax, ay))

    def smooth_move_to(
        self,
        x: int,
        y: int,
        duration_s: float = 0.0,
        on_step=None,
    ) -> None:
        """Smoothly glide the real Windows cursor at ~120 Hz along a gentle human quadratic arc."""
        sx, sy = self.get_cursor_pos()
        dx = x - sx
        dy = y - sy
        dist = (dx * dx + dy * dy) ** 0.5
        if dist < 6:
            self.move_to(x, y)
            if on_step:
                on_step(x, y)
            return
        # Distance-scaled natural Skydive duration (smoothly visible, zero robotic snap)
        eff_dur = duration_s if duration_s > 0 else max(0.22, min(0.46, 0.16 + dist / 3600.0))
        steps = max(20, min(58, int(round(eff_dur * 120))))
        # Subtle perpendicular Bézier curve (<= 16 px) for organic human hand trajectory
        arc_mag = min(16.0, dist * 0.032) if dist > 100 else 0.0
        nx, ny = (-dy / dist, dx / dist) if dist > 0 else (0.0, 0.0)
        cx = sx + dx * 0.5 + nx * arc_mag
        cy = sy + dy * 0.5 + ny * arc_mag
        t_start = time.perf_counter()
        step_dt = eff_dur / steps
        for i in range(1, steps + 1):
            t = i / steps
            # Quintic smootherstep: zero velocity & zero acceleration at endpoints
            u = t * t * t * (t * (6.0 * t - 15.0) + 10.0)
            omu = 1.0 - u
            ix = int(round(omu * omu * sx + 2.0 * omu * u * cx + u * u * x))
            iy = int(round(omu * omu * sy + 2.0 * omu * u * cy + u * u * y))
            self.move_to(ix, iy)
            if on_step:
                on_step(ix, iy)
            target_time = t_start + i * step_dt
            rem = target_time - time.perf_counter()
            if rem > 0.0015:
                time.sleep(rem)
        self.move_to(x, y)
        if on_step:
            on_step(x, y)

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None:
        self.smooth_move_to(x, y)
        time.sleep(0.015)
        btn = button.lower()
        if btn == "right":
            down, up = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
        elif btn == "middle":
            down, up = MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP
        else:
            down, up = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP
        for i in range(max(1, clicks)):
            self._send(self._mouse_event(down), self._mouse_event(up))
            if i + 1 < clicks:
                time.sleep(0.055)

    def drag(self, x1: int, y1: int, x2: int, y2: int, duration_s: float = 0.25) -> None:
        self.smooth_move_to(x1, y1, duration_s=0.14)
        time.sleep(0.02)
        self._send(self._mouse_event(MOUSEEVENTF_LEFTDOWN))
        steps = max(12, int(duration_s * 90))
        t_start = time.perf_counter()
        step_dt = duration_s / steps
        for i in range(1, steps + 1):
            t = i / steps
            ease = t * t * (3.0 - 2.0 * t)
            ix = int(round(x1 + (x2 - x1) * ease))
            iy = int(round(y1 + (y2 - y1) * ease))
            self.move_to(ix, iy)
            rem = (t_start + i * step_dt) - time.perf_counter()
            if rem > 0.001:
                time.sleep(rem)
        self._send(self._mouse_event(MOUSEEVENTF_LEFTUP))

    def scroll(self, x: int | None, y: int | None, dx: int, dy: int) -> None:
        if x is not None and y is not None:
            self.smooth_move_to(x, y, duration_s=0.12)
            time.sleep(0.015)
        if dy:
            # Smooth stepped scrolling instead of one abrupt wheel jolt
            total = int(dy * 120)
            chunks = max(3, min(8, abs(int(dy)) * 2))
            step = int(round(total / chunks))
            for idx in range(chunks):
                amt = total - step * (chunks - 1) if idx == chunks - 1 else step
                if amt:
                    self._send(self._mouse_event(MOUSEEVENTF_WHEEL, data=amt))
                    time.sleep(0.016)
        if dx:
            self._send(self._mouse_event(MOUSEEVENTF_HWHEEL, data=int(dx * 120)))

    def type_text(self, text: str, mode: str = "auto", char_delay_s: float = 0.0) -> None:
        if not text:
            return
        if mode == "clipboard" or (mode == "auto" and len(text) > 160 and "\n" in text):
            prev = self.get_clipboard()
            if self.set_clipboard(text):
                time.sleep(0.03)
                self.hotkey(["ctrl", "v"])
                time.sleep(0.08)
                self.set_clipboard(prev)
                return

        pace = char_delay_s if char_delay_s > 0 else (0.022 if (mode == "auto" and len(text) <= 120) else 0.0)
        events: list[_INPUT] = []
        for ch in text:
            if ch == "\r":
                continue
            if ch == "\n":
                self._send(self._key_event(vk=0x0D, flags=0), self._key_event(vk=0x0D, flags=KEYEVENTF_KEYUP))
                time.sleep(0.035)
                continue
            # Encode surrogate pairs properly for non-BMP characters (e.g. emoji)
            encoded = ch.encode("utf-16-le")
            char_events: list[_INPUT] = []
            for i in range(0, len(encoded), 2):
                code_unit = int.from_bytes(encoded[i : i + 2], "little")
                char_events.append(self._key_event(vk=0, scan=code_unit, flags=KEYEVENTF_UNICODE))
                char_events.append(self._key_event(vk=0, scan=code_unit, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
            if pace > 0:
                self._send(*char_events)
                time.sleep(pace * (1.8 if ch in " ,.;:!?" else 1.0))
            else:
                events.extend(char_events)
                if len(events) >= 64:
                    self._send(*events)
                    events.clear()
                    time.sleep(0.01)
        if events:
            self._send(*events)

    def press_key(self, key: str) -> None:
        vk = _vk_from_name(key)
        if vk is None:
            if len(key) == 1:
                self.type_text(key, mode="unicode")
            return
        ext = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
        self._send(self._key_event(vk=vk, flags=ext), self._key_event(vk=vk, flags=ext | KEYEVENTF_KEYUP))

    def hotkey(self, keys: list[str]) -> None:
        expanded: list[str] = []
        for raw_k in keys:
            for part in str(raw_k).split("+"):
                cleaned = part.strip()
                if cleaned:
                    expanded.append(cleaned)
        vks = [vk for k in expanded if (vk := _vk_from_name(k)) is not None]
        if not vks:
            return
        downs = [self._key_event(vk=vk, flags=(KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0)) for vk in vks]
        ups = [
            self._key_event(vk=vk, flags=((KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0) | KEYEVENTF_KEYUP))
            for vk in reversed(vks)
        ]
        self._send(*downs)
        time.sleep(0.025)
        self._send(*ups)

    def open_app(self, app_name: str) -> tuple[bool, str]:
        cleaned = app_name.strip()
        if not cleaned:
            return False, "Missing app name or URL."
        if self.focus_app(cleaned):
            return True, f"Switched to {cleaned}"
        target = APP_ALIASES.get(cleaned.lower(), cleaned)
        try:
            os.startfile(target)  # type: ignore[attr-defined]
            return True, f"Launched {target}"
        except Exception:
            try:
                subprocess.Popen(
                    ["cmd", "/c", "start", "", target],
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                return True, f"Launched {target}"
            except Exception as exc:
                return False, f"Failed to launch '{app_name}': {exc}"

    def focus_app(self, app_name: str) -> bool:
        """Find a visible top-level window matching app_name and reliably bring it to foreground."""
        query = app_name.strip().lower().removesuffix(".exe")
        alias = APP_ALIASES.get(query, query).removesuffix(".exe")
        if not query or query.startswith(("http://", "https://", "ms-settings:")):
            return False
        exact_exe_matches: list[int] = []
        fallback_matches: list[int] = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

        def _enum(hwnd: int, _lp: int) -> bool:
            if not self._user32.IsWindowVisible(hwnd):
                return True
            tlen = self._user32.GetWindowTextLengthW(hwnd)
            if tlen <= 0:
                return True
            rect = wt.RECT()
            if self._user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                if (rect.right - rect.left) < 120 or (rect.bottom - rect.top) < 80:
                    return True
            tbuf = ctypes.create_unicode_buffer(tlen + 1)
            self._user32.GetWindowTextW(hwnd, tbuf, tlen + 1)
            title_low = tbuf.value.lower()
            if "airpilot" in title_low:
                return True
            exe_low = ""
            pid = wt.DWORD(0)
            self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value:
                ph = self._kernel32.OpenProcess(0x0400 | 0x0010, False, pid.value)
                if ph:
                    try:
                        ebuf = ctypes.create_unicode_buffer(512)
                        sz = wt.DWORD(512)
                        if self._kernel32.QueryFullProcessImageNameW(ph, 0, ebuf, ctypes.byref(sz)):
                            exe_low = os.path.basename(ebuf.value).lower().removesuffix(".exe")
                    finally:
                        self._kernel32.CloseHandle(ph)
            if exe_low == query or exe_low == alias:
                exact_exe_matches.append(hwnd)
                return False
            if query in exe_low or (len(query) >= 4 and query in title_low):
                fallback_matches.append(hwnd)
            return True

        self._user32.EnumWindows(WNDENUMPROC(_enum), 0)
        targets = exact_exe_matches or fallback_matches
        if not targets:
            return False
        hwnd = targets[0]
        if self._user32.IsIconic(hwnd):
            self._user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        else:
            self._user32.ShowWindow(hwnd, 5)  # SW_SHOW

        fg = self._user32.GetForegroundWindow()
        fg_tid = self._user32.GetWindowThreadProcessId(fg, None) if fg else 0
        cur_tid = self._kernel32.GetCurrentThreadId()
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(self._user32.AttachThreadInput(cur_tid, fg_tid, True))
        try:
            self._user32.BringWindowToTop(hwnd)
            self._user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                self._user32.AttachThreadInput(cur_tid, fg_tid, False)

        if self._user32.GetForegroundWindow() != hwnd:
            self.press_key("alt")
            self._user32.SetForegroundWindow(hwnd)
        return True

    def _list_uia_elements(self, hwnd: int, app_name: str, max_elements: int) -> list[UIElement]:
        """Query native Windows UI Automation (exposes Chrome/Edge/Electron tabs, links, address bars, buttons)."""
        try:
            import comtypes  # type: ignore
            import comtypes.client  # type: ignore
        except Exception:
            return []

        try:
            comtypes.CoInitialize()
        except Exception:
            pass

        try:
            gen_dir = APP_DIR / "comtypes_gen"
            gen_dir.mkdir(parents=True, exist_ok=True)
            comtypes.client.gen_dir = str(gen_dir)
            if str(gen_dir) not in sys.path:
                sys.path.insert(0, str(gen_dir))

            uia_mod = comtypes.client.GetModule("UIAutomationCore.dll")
            tls = getattr(self, "_uia_tls", None)
            if tls is None:
                tls = threading.local()
                self._uia_tls = tls
            uia = getattr(tls, "uia", None)
            if uia is None:
                uia = comtypes.client.CreateObject("{ff48dba4-60ef-4201-aa87-54103eef594e}", interface=uia_mod.IUIAutomation)
                tls.uia = uia

            root = uia.ElementFromHandle(hwnd)
            if not root:
                return []
            # UIA_ControlTypePropertyId=30003: Button, CheckBox, ComboBox, Edit, Hyperlink, MenuItem, TabItem
            ctrl_ids = [50000, 50002, 50003, 50004, 50005, 50011, 50019]
            cond = uia.CreatePropertyCondition(30003, ctrl_ids[0])
            for cid in ctrl_ids[1:]:
                cond = uia.CreateOrCondition(cond, uia.CreatePropertyCondition(30003, cid))

            found = root.FindAll(uia_mod.TreeScope_Descendants, cond)
            if not found:
                return []

            elements: list[UIElement] = []
            seen_boxes: set[tuple[str, int, int]] = set()
            total = min(int(found.Length), max_elements * 4)
            for idx in range(total):
                if len(elements) >= max_elements:
                    break
                el = found.GetElement(idx)
                try:
                    if el.CurrentIsOffscreen:
                        continue
                    title = (el.CurrentName or "").strip()
                    role = (el.CurrentLocalizedControlType or "").strip() or "control"
                    if not title and role not in {"edit", "combo box"}:
                        continue
                    rect = el.CurrentBoundingRectangle
                    w = int(rect.right - rect.left)
                    h = int(rect.bottom - rect.top)
                    if w < 8 or h < 8:
                        continue
                    dedupe = (title.lower(), int(rect.left) // 6, int(rect.top) // 6)
                    if dedupe in seen_boxes:
                        continue
                    seen_boxes.add(dedupe)
                    elements.append(
                        UIElement(
                            element_id=len(elements) + 1,
                            role=role,
                            title=title,
                            value="",
                            rect=Rect(int(rect.left), int(rect.top), w, h),
                            app_name=app_name,
                            enabled=bool(el.CurrentIsEnabled),
                        )
                    )
                except Exception:
                    continue
            return elements
        except Exception:
            return []

    def list_ui_elements(self, max_elements: int = 60) -> list[UIElement]:
        hwnd = self._user32.GetForegroundWindow()
        if not hwnd:
            return []
        app_name, _, _ = self.get_active_window()
        uia_elements = self._list_uia_elements(hwnd, app_name, max_elements)
        if uia_elements:
            return uia_elements

        elements: list[UIElement] = []

        WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

        def _enum_cb(child_hwnd: int, _lparam: int) -> bool:
            if len(elements) >= max_elements:
                return False
            if not self._user32.IsWindowVisible(child_hwnd):
                return True
            rect = wt.RECT()
            if not self._user32.GetWindowRect(child_hwnd, ctypes.byref(rect)):
                return True
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            if w < 10 or h < 10:
                return True
            tlen = self._user32.GetWindowTextLengthW(child_hwnd)
            tbuf = ctypes.create_unicode_buffer(tlen + 1)
            self._user32.GetWindowTextW(child_hwnd, tbuf, tlen + 1)
            title = tbuf.value.strip()
            cbuf = ctypes.create_unicode_buffer(128)
            self._user32.GetClassNameW(child_hwnd, cbuf, 128)
            cls_name = cbuf.value.strip()
            # Ignore Electron/Chromium wrapper surfaces that cover the whole app instead of real controls
            if cls_name in {
                "Chrome_WidgetWin_0",
                "Chrome_WidgetWin_1",
                "Chrome_RenderWidgetHostHWND",
                "Intermediate D3D Window",
                "DesktopWindowXamlSource",
            }:
                return True
            if not title and cls_name not in {"Edit", "RichEditD2DPT", "Button", "ComboBox"}:
                return True
            elements.append(
                UIElement(
                    element_id=len(elements) + 1,
                    role=cls_name,
                    title=title,
                    value="",
                    rect=Rect(int(rect.left), int(rect.top), int(w), int(h)),
                    app_name=app_name,
                    enabled=bool(self._user32.IsWindowEnabled(child_hwnd)),
                )
            )
            return True

        self._user32.EnumChildWindows(hwnd, WNDENUMPROC(_enum_cb), 0)
        return elements

    def get_clipboard(self) -> str:
        if not self._user32.OpenClipboard(None):
            return ""
        try:
            handle = self._user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return ""
            ptr = self._kernel32.GlobalLock(handle)
            if not ptr:
                return ""
            try:
                return ctypes.wstring_at(ptr)
            finally:
                self._kernel32.GlobalUnlock(handle)
        finally:
            self._user32.CloseClipboard()

    def set_clipboard(self, text: str) -> bool:
        data = text.encode("utf-16-le") + b"\x00\x00"
        if not self._user32.OpenClipboard(None):
            return False
        try:
            self._user32.EmptyClipboard()
            handle = self._kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
            if not handle:
                return False
            ptr = self._kernel32.GlobalLock(handle)
            if not ptr:
                return False
            try:
                ctypes.memmove(ptr, data, len(data))
            finally:
                self._kernel32.GlobalUnlock(handle)
            self._user32.SetClipboardData(CF_UNICODETEXT, handle)
            return True
        except Exception:
            return False
        finally:
            self._user32.CloseClipboard()

    def check_permissions(self) -> dict[str, Any]:
        is_admin = False
        try:
            is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            pass
        return {
            "platform": "windows",
            "screen_capture": True,
            "accessibility_input": True,
            "microphone": True,
            "elevated_admin": is_admin,
            "notes": (
                "Running with standard privileges (note: elevated UAC windows ignore non-elevated SendInput)."
                if not is_admin
                else "Running elevated — full input control including admin windows."
            ),
        }

    def make_window_click_through(self, win_id: int) -> bool:
        try:
            hwnd = wt.HWND(int(win_id))
            ex_style = self._user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            new_style = ex_style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
            self._user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
            return True
        except Exception:
            return False

    def exclude_window_from_capture(self, win_id: int, enabled: bool = True) -> bool:
        try:
            hwnd = wt.HWND(int(win_id))
            affinity = WDA_EXCLUDEFROMCAPTURE if enabled else WDA_NONE
            return bool(self._user32.SetWindowDisplayAffinity(hwnd, affinity))
        except Exception:
            return False
