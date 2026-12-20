"""Native macOS driver using Quartz CGEvent, AppKit NSWindow, AXUIElement checks, and osascript."""

from __future__ import annotations

import subprocess
import time
from typing import Any

from airpilot.core.models import Rect, UIElement
from airpilot.platform.base import PlatformDriver

MAC_KEYCODES: dict[str, int] = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19,
    "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28,
    "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "enter": 36, "return": 36,
    "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45,
    "m": 46, ".": 47, "tab": 48, "space": 49, "`": 50, "backspace": 51, "esc": 53,
    "escape": 53, "delete": 117, "del": 117, "home": 115, "end": 119, "pageup": 116,
    "page_up": 116, "pagedown": 121, "page_down": 121, "left": 123, "right": 124,
    "down": 125, "up": 126,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97,
    "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111,
}


class MacOSDriver(PlatformDriver):
    os_name = "macos"

    def __init__(self) -> None:
        self._quartz = None
        self._appkit = None
        self._app_services = None
        try:
            import Quartz  # type: ignore

            self._quartz = Quartz
        except Exception:
            pass
        try:
            import AppKit  # type: ignore

            self._appkit = AppKit
        except Exception:
            pass
        try:
            import ApplicationServices  # type: ignore

            self._app_services = ApplicationServices
        except Exception:
            pass

    def _require_quartz(self) -> Any:
        if self._quartz is None:
            raise RuntimeError(
                "pyobjc-framework-Quartz is required on macOS. Run: pip install pyobjc-framework-Quartz pyobjc-framework-Cocoa pyobjc-framework-ApplicationServices"
            )
        return self._quartz

    def get_active_window(self) -> tuple[str, str, Rect | None]:
        app_name = ""
        title = ""
        bounds: Rect | None = None
        if self._appkit is not None:
            try:
                ws = self._appkit.NSWorkspace.sharedWorkspace()
                front = ws.frontmostApplication()
                if front:
                    app_name = str(front.localizedName() or "")
            except Exception:
                pass
        if self._quartz is not None:
            try:
                opts = self._quartz.kCGWindowListOptionOnScreenOnly | self._quartz.kCGWindowListExcludeDesktopElements
                windows = self._quartz.CGWindowListCopyWindowInfo(opts, self._quartz.kCGNullWindowID) or []
                for win in windows:
                    if win.get("kCGWindowLayer", 1) != 0:
                        continue
                    owner = str(win.get("kCGWindowOwnerName", ""))
                    if app_name and owner != app_name:
                        continue
                    app_name = app_name or owner
                    title = str(win.get("kCGWindowName", "") or "")
                    b = win.get("kCGWindowBounds", {})
                    if b:
                        bounds = Rect(
                            int(b.get("X", 0)),
                            int(b.get("Y", 0)),
                            max(1, int(b.get("Width", 1))),
                            max(1, int(b.get("Height", 1))),
                        )
                    break
            except Exception:
                pass
        return app_name, title, bounds

    def get_cursor_pos(self) -> tuple[int, int]:
        q = self._require_quartz()
        event = q.CGEventCreate(None)
        loc = q.CGEventGetLocation(event)
        return int(loc.x), int(loc.y)

    def move_to(self, x: int, y: int) -> None:
        q = self._require_quartz()
        ev = q.CGEventCreateMouseEvent(None, q.kCGEventMouseMoved, (float(x), float(y)), q.kCGMouseButtonLeft)
        q.CGEventPost(q.kCGHIDEventTap, ev)

    def smooth_move_to(self, x: int, y: int, duration_s: float = 0.0, on_step=None) -> None:
        sx, sy = self.get_cursor_pos()
        dist = ((x - sx) ** 2 + (y - sy) ** 2) ** 0.5
        if dist < 6:
            self.move_to(x, y)
            if on_step:
                on_step(x, y)
            return
        eff_dur = duration_s if duration_s > 0 else max(0.11, min(0.28, 0.09 + dist / 4500.0))
        steps = max(14, min(36, int(round(eff_dur * 90))))
        t_start = time.perf_counter()
        step_dt = eff_dur / steps
        for i in range(1, steps + 1):
            t = i / steps
            ease = t * t * t * (t * (6.0 * t - 15.0) + 10.0)
            ix = int(round(sx + (x - sx) * ease))
            iy = int(round(sy + (y - sy) * ease))
            self.move_to(ix, iy)
            if on_step:
                on_step(ix, iy)
            rem = (t_start + i * step_dt) - time.perf_counter()
            if rem > 0.0015:
                time.sleep(rem)
        self.move_to(x, y)
        if on_step:
            on_step(x, y)

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None:
        q = self._require_quartz()
        btn = button.lower()
        if btn == "right":
            down_t, up_t, mb = q.kCGEventRightMouseDown, q.kCGEventRightMouseUp, q.kCGMouseButtonRight
        elif btn == "middle":
            down_t, up_t, mb = q.kCGEventOtherMouseDown, q.kCGEventOtherMouseUp, q.kCGMouseButtonCenter
        else:
            down_t, up_t, mb = q.kCGEventLeftMouseDown, q.kCGEventLeftMouseUp, q.kCGMouseButtonLeft

        point = (float(x), float(y))
        self.smooth_move_to(x, y)
        time.sleep(0.018)
        for i in range(1, max(1, clicks) + 1):
            ev_down = q.CGEventCreateMouseEvent(None, down_t, point, mb)
            q.CGEventSetIntegerValueField(ev_down, q.kCGMouseEventClickState, i)
            q.CGEventPost(q.kCGHIDEventTap, ev_down)
            ev_up = q.CGEventCreateMouseEvent(None, up_t, point, mb)
            q.CGEventSetIntegerValueField(ev_up, q.kCGMouseEventClickState, i)
            q.CGEventPost(q.kCGHIDEventTap, ev_up)
            time.sleep(0.04)

    def drag(self, x1: int, y1: int, x2: int, y2: int, duration_s: float = 0.25) -> None:
        q = self._require_quartz()
        ev_down = q.CGEventCreateMouseEvent(None, q.kCGEventLeftMouseDown, (float(x1), float(y1)), q.kCGMouseButtonLeft)
        q.CGEventPost(q.kCGHIDEventTap, ev_down)
        steps = max(6, int(duration_s * 60))
        for i in range(1, steps + 1):
            t = i / steps
            ix = x1 + (x2 - x1) * t
            iy = y1 + (y2 - y1) * t
            ev_drag = q.CGEventCreateMouseEvent(None, q.kCGEventLeftMouseDragged, (ix, iy), q.kCGMouseButtonLeft)
            q.CGEventPost(q.kCGHIDEventTap, ev_drag)
            time.sleep(duration_s / steps)
        ev_up = q.CGEventCreateMouseEvent(None, q.kCGEventLeftMouseUp, (float(x2), float(y2)), q.kCGMouseButtonLeft)
        q.CGEventPost(q.kCGHIDEventTap, ev_up)

    def scroll(self, x: int | None, y: int | None, dx: int, dy: int) -> None:
        q = self._require_quartz()
        if x is not None and y is not None:
            self.move_to(x, y)
            time.sleep(0.015)
        ev = q.CGEventCreateScrollWheelEvent(None, q.kCGScrollEventUnitLine, 2, int(dy), int(-dx))
        q.CGEventPost(q.kCGHIDEventTap, ev)

    def type_text(self, text: str, mode: str = "auto") -> None:
        if not text:
            return
        if mode == "clipboard" or (mode == "auto" and len(text) > 120 and "\n" in text):
            prev = self.get_clipboard()
            if self.set_clipboard(text):
                time.sleep(0.03)
                self.hotkey(["cmd", "v"])
                time.sleep(0.08)
                self.set_clipboard(prev)
                return

        q = self._require_quartz()
        for chunk_start in range(0, len(text), 20):
            chunk = text[chunk_start : chunk_start + 20]
            for ch in chunk:
                if ch == "\n":
                    self.press_key("return")
                    continue
                ev_down = q.CGEventCreateKeyboardEvent(None, 0, True)
                q.CGEventKeyboardSetUnicodeString(ev_down, len(ch), ch)
                q.CGEventPost(q.kCGHIDEventTap, ev_down)
                ev_up = q.CGEventCreateKeyboardEvent(None, 0, False)
                q.CGEventKeyboardSetUnicodeString(ev_up, len(ch), ch)
                q.CGEventPost(q.kCGHIDEventTap, ev_up)
            time.sleep(0.01)

    def press_key(self, key: str) -> None:
        q = self._require_quartz()
        k = key.strip().lower()
        code = MAC_KEYCODES.get(k)
        if code is None:
            if len(key) == 1:
                self.type_text(key, mode="unicode")
            return
        ev_down = q.CGEventCreateKeyboardEvent(None, code, True)
        q.CGEventPost(q.kCGHIDEventTap, ev_down)
        ev_up = q.CGEventCreateKeyboardEvent(None, code, False)
        q.CGEventPost(q.kCGHIDEventTap, ev_up)

    def hotkey(self, keys: list[str]) -> None:
        q = self._require_quartz()
        expanded: list[str] = []
        for raw_k in keys:
            for part in str(raw_k).split("+"):
                cleaned = part.strip()
                if cleaned:
                    expanded.append(cleaned)
        flags = 0
        main_key: str | None = None
        for k in expanded:
            low = k.lower()
            if low in {"cmd", "command", "meta", "super"}:
                flags |= q.kCGEventFlagMaskCommand
            elif low in {"ctrl", "control"}:
                flags |= q.kCGEventFlagMaskControl
            elif low in {"alt", "option"}:
                flags |= q.kCGEventFlagMaskAlternate
            elif low == "shift":
                flags |= q.kCGEventFlagMaskShift
            else:
                main_key = low
        if not main_key:
            return
        code = MAC_KEYCODES.get(main_key)
        if code is None:
            return
        ev_down = q.CGEventCreateKeyboardEvent(None, code, True)
        q.CGEventSetFlags(ev_down, flags)
        q.CGEventPost(q.kCGHIDEventTap, ev_down)
        ev_up = q.CGEventCreateKeyboardEvent(None, code, False)
        q.CGEventSetFlags(ev_up, flags)
        q.CGEventPost(q.kCGHIDEventTap, ev_up)

    def open_app(self, app_name: str) -> tuple[bool, str]:
        try:
            proc = subprocess.run(["open", "-a", app_name], capture_output=True, text=True, timeout=10)
            if proc.returncode == 0:
                return True, f"Opened {app_name}"
            return False, (proc.stderr or proc.stdout or f"Failed to open {app_name}").strip()
        except Exception as exc:
            return False, str(exc)

    def focus_app(self, app_name: str) -> bool:
        try:
            proc = subprocess.run(
                ["osascript", "-e", f'tell application "{app_name}" to activate'],
                capture_output=True,
                text=True,
                timeout=3,
            )
            return proc.returncode == 0
        except Exception:
            return False

    def list_ui_elements(self, max_elements: int = 60) -> list[UIElement]:
        # Uses AppleScript System Events as a clean Accessibility bridge (requires Accessibility permission).
        script = f"""
        tell application "System Events"
            set frontProc to first process whose frontmost is true
            set appName to name of frontProc
            set out to ""
            try
                set elems to entire contents of window 1 of frontProc
                set cnt to 0
                repeat with el in elems
                    if cnt >= {max_elements} then exit repeat
                    try
                        set r to role of el
                        if r is in {{"AXButton", "AXTextField", "AXTextArea", "AXMenuItem", "AXLink", "AXCheckBox", "AXPopUpButton"}} then
                            set t to name of el
                            set p to position of el
                            set s to size of el
                            set out to out & appName & "||" & r & "||" & t & "||" & (item 1 of p) & "," & (item 2 of p) & "," & (item 1 of s) & "," & (item 2 of s) & linefeed
                            set cnt to cnt + 1
                        end if
                    end try
                end repeat
            end try
            return out
        end tell
        """
        elements: list[UIElement] = []
        try:
            proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=3.0)
            for line in proc.stdout.splitlines():
                parts = line.split("||")
                if len(parts) != 4:
                    continue
                app_name, role, title, coords = parts
                nums = [int(float(v)) for v in coords.split(",")]
                if len(nums) != 4 or nums[2] <= 0 or nums[3] <= 0:
                    continue
                elements.append(
                    UIElement(
                        element_id=len(elements) + 1,
                        role=role,
                        title=title.strip(),
                        value="",
                        rect=Rect(nums[0], nums[1], nums[2], nums[3]),
                        app_name=app_name,
                    )
                )
        except Exception:
            pass
        return elements

    def get_clipboard(self) -> str:
        try:
            proc = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=3)
            return proc.stdout
        except Exception:
            return ""

    def set_clipboard(self, text: str) -> bool:
        try:
            subprocess.run(["pbcopy"], input=text, text=True, timeout=3, check=True)
            return True
        except Exception:
            return False

    def check_permissions(self) -> dict[str, Any]:
        accessibility = False
        screen_capture = False
        if self._app_services is not None:
            try:
                accessibility = bool(self._app_services.AXIsProcessTrusted())
            except Exception:
                pass
        if self._quartz is not None and hasattr(self._quartz, "CGPreflightScreenCaptureAccess"):
            try:
                screen_capture = bool(self._quartz.CGPreflightScreenCaptureAccess())
            except Exception:
                pass
        notes = []
        if not accessibility:
            notes.append("Grant Accessibility permission in System Settings > Privacy & Security > Accessibility.")
        if not screen_capture:
            notes.append("Grant Screen Recording permission in System Settings > Privacy & Security > Screen Recording.")
        return {
            "platform": "macos",
            "screen_capture": screen_capture,
            "accessibility_input": accessibility,
            "microphone": True,
            "notes": " ".join(notes) or "All required macOS permissions are granted.",
        }

    def _nswindow_from_view(self, win_id: int) -> Any:
        if self._appkit is None:
            return None
        try:
            import objc  # type: ignore

            view = objc.objc_object(c_void_p=int(win_id))
            return view.window() if hasattr(view, "window") else None
        except Exception:
            return None

    def make_window_click_through(self, win_id: int) -> bool:
        win = self._nswindow_from_view(win_id)
        if win is None:
            return False
        try:
            win.setIgnoresMouseEvents_(True)
            # Appear across all Spaces & fullscreen apps
            win.setCollectionBehavior_((1 << 0) | (1 << 8))
            return True
        except Exception:
            return False

    def exclude_window_from_capture(self, win_id: int, enabled: bool = True) -> bool:
        win = self._nswindow_from_view(win_id)
        if win is None:
            return False
        try:
            # NSWindowSharingNone = 0, NSWindowSharingReadOnly = 1
            win.setSharingType_(0 if enabled else 1)
            return True
        except Exception:
            return False
