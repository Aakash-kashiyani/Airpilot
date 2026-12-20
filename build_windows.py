"""Build a standalone Windows application bundle (dist/AirPilot/AirPilot.exe) using PyInstaller."""

from __future__ import annotations

import pathlib
import subprocess
import sys


def main() -> int:
    root = pathlib.Path(__file__).resolve().parent
    ico = root / "assets" / "airpilot.ico"
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--windowed",
        "--name",
        "AirPilot",
        *(["--icon", str(ico)] if ico.exists() else []),
        *(["--add-data", f"{root / 'assets'};assets"] if (root / "assets").exists() else []),
        "--collect-submodules",
        "airpilot",
        "--collect-submodules",
        "pynput",
        "--collect-submodules",
        "comtypes",
        "--collect-data",
        "faster_whisper",
        "--hidden-import",
        "keyring.backends.Windows",
        "--hidden-import",
        "sounddevice",
        "--hidden-import",
        "google.genai",
        "--hidden-import",
        "openai",
        "--hidden-import",
        "anthropic",
        "airpilot/main.py",
    ]
    print("Running:", " ".join(cmd))
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
