"""Locate Steam, the Airport CEO install, and read/write launch options.

Cross-platform. Everything that touches the filesystem is best-effort and
returns ``None`` rather than raising when something isn't found, so the caller
can fall back to asking the user.
"""

from __future__ import annotations

import os
import platform
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import vdf

# Airport CEO's Steam application id.
AIRPORT_CEO_APPID = "673610"
GAME_DIR_NAME = "Airport CEO"


@dataclass
class SteamInfo:
    steam_root: Path
    game_dir: Path | None = None
    library_root: Path | None = None  # the library that contains the game
    user_config_files: list[Path] = field(default_factory=list)  # localconfig.vdf paths


def _candidate_steam_roots() -> list[Path]:
    system = platform.system()
    home = Path.home()
    roots: list[Path] = []
    if system == "Windows":
        # Registry is the source of truth; fall back to common install dirs.
        reg = _windows_steam_path_from_registry()
        if reg:
            roots.append(reg)
        for base in (
            os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
            os.environ.get("ProgramFiles", r"C:\Program Files"),
        ):
            roots.append(Path(base) / "Steam")
    elif system == "Darwin":
        roots.append(home / "Library" / "Application Support" / "Steam")
    else:  # Linux and everything else
        roots.extend(
            [
                home / ".steam" / "steam",
                home / ".local" / "share" / "Steam",
                home / ".steam" / "root",
                # Flatpak
                home / ".var" / "app" / "com.valvesoftware.Steam" / "data" / "Steam",
            ]
        )
    # De-dup while keeping order.
    seen: set[str] = set()
    out: list[Path] = []
    for r in roots:
        key = str(r)
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


def _windows_steam_path_from_registry() -> Path | None:
    if platform.system() != "Windows":
        return None
    try:
        import winreg  # type: ignore
    except ImportError:
        return None
    for hive, key in (
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"),
    ):
        try:
            with winreg.OpenKey(hive, key) as k:
                for value_name in ("SteamPath", "InstallPath"):
                    try:
                        val, _ = winreg.QueryValueEx(k, value_name)
                        if val:
                            return Path(val)
                    except FileNotFoundError:
                        continue
        except OSError:
            continue
    return None


def find_steam() -> SteamInfo | None:
    for root in _candidate_steam_roots():
        if (root / "steamapps").is_dir() or (root / "config").is_dir():
            info = SteamInfo(steam_root=root)
            _populate_game(info)
            _populate_user_configs(info)
            return info
    return None


def _library_paths(steam_root: Path) -> list[Path]:
    """Read libraryfolders.vdf → list of Steam library roots (incl. steam_root)."""
    libs: list[Path] = [steam_root]
    lf = steam_root / "steamapps" / "libraryfolders.vdf"
    if not lf.is_file():
        return libs
    try:
        data = vdf.loads(lf.read_text(encoding="utf-8", errors="replace"))
    except vdf.VDFError:
        return libs
    folders = data.get("libraryfolders") or data.get("LibraryFolders") or {}
    if isinstance(folders, dict):
        for _idx, entry in folders.items():
            if isinstance(entry, dict) and "path" in entry:
                libs.append(Path(str(entry["path"])))
            elif isinstance(entry, str):  # very old format: numbered path strings
                libs.append(Path(entry))
    # De-dup.
    seen: set[str] = set()
    out: list[Path] = []
    for p in libs:
        if str(p) not in seen:
            seen.add(str(p))
            out.append(p)
    return out


def _library_has_appid(lib: Path, appid: str) -> bool:
    manifest = lib / "steamapps" / f"appmanifest_{appid}.acf"
    return manifest.is_file()


def _populate_game(info: SteamInfo) -> None:
    for lib in _library_paths(info.steam_root):
        candidate = lib / "steamapps" / "common" / GAME_DIR_NAME
        if _library_has_appid(lib, AIRPORT_CEO_APPID) or candidate.is_dir():
            info.library_root = lib
            if candidate.is_dir():
                info.game_dir = candidate
            return


def _populate_user_configs(info: SteamInfo) -> None:
    userdata = info.steam_root / "userdata"
    if not userdata.is_dir():
        return
    for user_dir in userdata.iterdir():
        cfg = user_dir / "config" / "localconfig.vdf"
        if cfg.is_file():
            info.user_config_files.append(cfg)


# --- launch options --------------------------------------------------------

def is_steam_running() -> bool:
    """Best-effort check whether the Steam client is currently running."""
    system = platform.system()
    try:
        if system == "Windows":
            out = os.popen('tasklist /FI "IMAGENAME eq steam.exe" /NH').read().lower()
            return "steam.exe" in out
        else:
            # pgrep is present on macOS and most Linux distros.
            return os.system("pgrep -x steam >/dev/null 2>&1") == 0
    except Exception:
        return False


def looks_like_game_dir(path: Path) -> bool:
    """Heuristic: does this folder actually look like an Airport CEO install?

    Used to sanity-check a folder the user picks by hand, so we can warn them
    if they selected e.g. their Steam root instead of the game folder itself.
    """
    if not path.is_dir():
        return False
    markers = [
        "Airport CEO.exe",
        "AirportCEO.exe",
        "Airport CEO_Data",
        "AirportCEO_Data",
        "Airport CEO.app",  # macOS
        "run_bepinex.sh",  # already-modded install
    ]
    for m in markers:
        if (path / m).exists():
            return True
    # Fall back to "any Unity data folder is present".
    return any(p.name.endswith("_Data") for p in path.iterdir() if p.is_dir())


def is_game_running() -> bool:
    """Best-effort check whether Airport CEO itself is running.

    Matches the game executable ("Airport CEO.exe", with a space), which is
    distinct from this installer's own process name
    ("AirportCEO-Mod-Installer.exe", no space) so we never mistake ourselves
    for the game. On Linux the game runs under Proton, but the Windows exe name
    still appears in the process command line.
    """
    system = platform.system()
    try:
        if system == "Windows":
            out = os.popen("tasklist /NH").read().lower()
            return "airport ceo.exe" in out
        else:
            # -f matches the full command line; -i is case-insensitive.
            return os.system('pgrep -fi "airport ceo" >/dev/null 2>&1') == 0
    except Exception:
        return False


def set_launch_options(config_file: Path, appid: str, launch_options: str) -> bool:
    """Set LaunchOptions for ``appid`` in a localconfig.vdf. Returns True on write.

    Caller MUST ensure Steam is closed first, otherwise Steam overwrites the
    file on exit and the change is lost.
    """
    try:
        data = vdf.loads(config_file.read_text(encoding="utf-8", errors="replace"))
    except (OSError, vdf.VDFError):
        return False

    # Path is case-insensitive in Steam; match keys leniently.
    node = _get_ci(data, "UserLocalConfigStore")
    for part in ("Software", "Valve", "Steam", "apps"):
        node = _get_ci(node, part) if node is not None else None
    if node is None:
        return False
    app_node = _get_ci(node, appid)
    if app_node is None:
        # Create the app entry if the user has options but never set one for it.
        from collections import OrderedDict
        app_node = OrderedDict()
        node[appid] = app_node
    app_node["LaunchOptions"] = launch_options

    backup = config_file.with_suffix(config_file.suffix + ".bak")
    try:
        if not backup.exists():
            backup.write_text(config_file.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
        config_file.write_text(vdf.dumps(data), encoding="utf-8")
        return True
    except OSError:
        return False


def get_launch_options(config_file: Path, appid: str) -> str | None:
    """Read the current LaunchOptions for ``appid``, or None if unset/unreadable."""
    try:
        data = vdf.loads(config_file.read_text(encoding="utf-8", errors="replace"))
    except (OSError, vdf.VDFError):
        return None
    node = _get_ci(data, "UserLocalConfigStore")
    for part in ("Software", "Valve", "Steam", "apps"):
        node = _get_ci(node, part) if node is not None else None
    app_node = _get_ci(node, appid) if node is not None else None
    if isinstance(app_node, dict):
        val = _get_ci(app_node, "LaunchOptions")
        return val if isinstance(val, str) else None
    return None


def _get_ci(node: object, key: str):
    """Case-insensitive dict lookup that preserves the underlying dict."""
    if not isinstance(node, dict):
        return None
    if key in node:
        return node[key]
    low = key.lower()
    for k in node:
        if isinstance(k, str) and k.lower() == low:
            return node[k]
    return None
