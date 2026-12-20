"""Abstract cross-platform OS driver contract for Windows and macOS."""

from __future__ import annotations

import subprocess
import sys
from abc import ABC, abstractmethod
from typing import Any

import mss
from PIL import Image

from airpilot.core.models import MonitorInfo, Rect, UIElement


class PlatformDriver(ABC):
    """OS-specific screen capture, input injection, UI tree, clipboard, and overlay helpers."""

    os_name: str = sys.platform

    def list_monitors(self) -> list[MonitorInfo]:
        monitors: list[MonitorInfo] = []
        mss_cls = getattr(mss, "MSS", None) or mss.mss
        with mss_cls() as sct:
            for idx, mon in enumerate(sct.monitors[1:], start=1):
                monitors.append(
                    MonitorInfo(
                        index=idx,
                        name=f"Display {idx}",
                        rect=Rect(
                            x=int(mon["left"]),
                            y=int(mon["top"]),
                            width=int(mon["width"]),
                            height=int(mon["height"]),
                        ),
                        scale_factor=1.0,
                        is_primary=(idx == 1),
                    )
                )
        return monitors

    def capture_rect(self, rect: Rect) -> Image.Image:
        region = {
            "left": int(rect.x),
            "top": int(rect.y),
            "width": max(1, int(rect.width)),
            "height": max(1, int(rect.height)),
        }
        mss_cls = getattr(mss, "MSS", None) or mss.mss
        with mss_cls() as sct:
            shot = sct.grab(region)
            return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    def capture_monitor(self, monitor_index: int = 1) -> tuple[Image.Image, Rect]:
        monitors = self.list_monitors()
        if not monitors:
            raise RuntimeError("No displays detected")
        idx = max(1, min(len(monitors), monitor_index))
        rect = monitors[idx - 1].rect
        return self.capture_rect(rect), rect

    def run_shell(self, command: str, timeout_s: float = 25.0) -> tuple[int, str]:
        if sys.platform == "win32":
            cmd = ["powershell", "-NoProfile", "-Command", command]
        else:
            cmd = ["/bin/zsh", "-lc", command] if sys.platform == "darwin" else ["/bin/sh", "-lc", command]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                errors="replace",
            )
            out = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
            return proc.returncode, out.strip()[:4000]
        except subprocess.TimeoutExpired:
            return 124, f"Command timed out after {timeout_s}s"
        except Exception as exc:
            return 1, str(exc)

    @abstractmethod
    def get_active_window(self) -> tuple[str, str, Rect | None]:
        """Return (app_name, window_title, bounds)."""

    @abstractmethod
    def get_cursor_pos(self) -> tuple[int, int]:
        """Return current cursor position in virtual-desktop pixels."""

    @abstractmethod
    def move_to(self, x: int, y: int) -> None: ...

    @abstractmethod
    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None: ...

    @abstractmethod
    def drag(self, x1: int, y1: int, x2: int, y2: int, duration_s: float = 0.25) -> None: ...

    @abstractmethod
    def scroll(self, x: int | None, y: int | None, dx: int, dy: int) -> None: ...

    @abstractmethod
    def type_text(self, text: str, mode: str = "auto") -> None: ...

    @abstractmethod
    def press_key(self, key: str) -> None: ...

    @abstractmethod
    def hotkey(self, keys: list[str]) -> None: ...

    @abstractmethod
    def open_app(self, app_name: str) -> tuple[bool, str]: ...

    def focus_app(self, app_name: str) -> bool:
        """Bring an already-running application window to the foreground if found."""
        return False

    @abstractmethod
    def list_ui_elements(self, max_elements: int = 60) -> list[UIElement]: ...

    @abstractmethod
    def get_clipboard(self) -> str: ...

    @abstractmethod
    def set_clipboard(self, text: str) -> bool: ...

    @abstractmethod
    def check_permissions(self) -> dict[str, Any]: ...

    @abstractmethod
    def make_window_click_through(self, win_id: int) -> bool: ...

    @abstractmethod
    def exclude_window_from_capture(self, win_id: int, enabled: bool = True) -> bool: ...
