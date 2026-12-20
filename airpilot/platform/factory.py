"""Platform driver factory."""

from __future__ import annotations

import sys

from airpilot.platform.base import PlatformDriver


def create_platform_driver() -> PlatformDriver:
    if sys.platform == "win32":
        from airpilot.platform.windows import WindowsDriver

        return WindowsDriver()
    if sys.platform == "darwin":
        from airpilot.platform.macos import MacOSDriver

        return MacOSDriver()
    # Clean headless/Linux fallback for CI tests or future Linux support
    from airpilot.platform.windows import WindowsDriver  # pragma: no cover

    raise NotImplementedError(f"Unsupported OS: {sys.platform}. AirPilot targets Windows and macOS.")
