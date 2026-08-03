"""Build a single-file executable for the current OS with PyInstaller.

Run on each target OS (PyInstaller does not cross-compile):

    python -m pip install pyinstaller
    python build.py

Outputs to ``dist/``:
    Windows -> AirportCEO-Mod-Installer.exe
    macOS   -> AirportCEO-Mod-Installer.app (and a bare binary)
    Linux   -> AirportCEO-Mod-Installer
"""

from __future__ import annotations

import platform
import subprocess
import sys

APP_NAME = "AirportCEO-Mod-Installer"


def main() -> int:
    system = platform.system()
    args = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--name",
        APP_NAME,
        # GUI app: no console window on Windows/macOS. CLI still works via args
        # because main.py checks sys.argv before importing tkinter.
        "--windowed",
        "main.py",
    ]
    if system == "Windows":
        # Keep a console so --help / CLI output is visible when run in a terminal.
        args.remove("--windowed")
    print("Running:", " ".join(args))
    return subprocess.call(args)


if __name__ == "__main__":
    raise SystemExit(main())
