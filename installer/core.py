"""Orchestration: detect environment, download loader, extract, post-install.

The whole flow is driven by :func:`run_install`, which reports progress through
a small callback so both the GUI and the CLI can share it.
"""

from __future__ import annotations

import platform
import shutil
import zipfile
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable

from . import github, steam

# The launch-option strings the loader needs, by platform.
LINUX_LAUNCH_OPTION = 'WINEDLLOVERRIDES="winhttp.dll=n,b" %command%'
# Mac uses the run_bepinex.sh script the archive ships; %s is the game dir.
MAC_LAUNCH_OPTION_TEMPLATE = '"{game_dir}/run_bepinex.sh" %command%'

# We record the installed release tag here so re-runs can tell "already up to
# date" from "needs an update". Pre-existing manual installs won't have it;
# those are left alone unless the user ticks repair/force.
VERSION_MARKER_NAME = ".modloader_installed_version"

# Files and folders the loader adds to the game directory. Used by the
# uninstaller. NOTE: removing BepInEx also removes any mods the user placed in
# BepInEx/plugins — callers must warn/confirm first.
LOADER_FILES = [
    "winhttp.dll",
    "doorstop_config.ini",
    ".doorstop_version",
    "run_bepinex.sh",  # macOS
    "changelog.txt",
    "blacklist.txt",
]
LOADER_DIRS = [
    "BepInEx",
    "doorstop_libs",  # macOS
]


def _marker_path(game_dir: Path) -> Path:
    return game_dir / "BepInEx" / VERSION_MARKER_NAME


def installed_version(game_dir: Path) -> str | None:
    """Return the release tag recorded by a previous run, or None."""
    marker = _marker_path(game_dir)
    if marker.is_file():
        try:
            return marker.read_text(encoding="utf-8").strip() or None
        except OSError:
            return None
    return None


def _write_version_marker(game_dir: Path, tag: str) -> None:
    marker = _marker_path(game_dir)
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(tag, encoding="utf-8")
    except OSError:
        pass  # non-fatal; only affects the up-to-date check on the next run


def is_installed(game_dir: Path) -> bool:
    """True if a BepInEx install already exists in the game folder."""
    return (game_dir / "BepInEx").is_dir()


class Level(Enum):
    INFO = "info"
    OK = "ok"
    WARN = "warn"
    ERROR = "error"
    ACTION = "action"  # something the user must do by hand


@dataclass
class Progress:
    """A single reportable step or status line."""

    level: Level
    message: str
    percent: float | None = None  # 0..100 for the download bar, else None


Reporter = Callable[[Progress], None]


@dataclass
class Plan:
    """What we decided to do for this machine, before executing."""

    system: str
    is_steam: bool
    game_dir: Path
    asset_name: str
    launch_option: str | None
    steam: steam.SteamInfo | None
    notes: list[str] = field(default_factory=list)


def _asset_for(system: str, is_steam: bool) -> str:
    if system == "Windows":
        return "Windows-Steam.zip" if is_steam else "Windows-Other.zip"
    if system == "Darwin":
        return "Mac-Steam.zip" if is_steam else "Mac-Other.zip"
    # Linux runs the game via Proton, so it uses the Windows-Steam build.
    return "Windows-Steam.zip"


def build_plan(game_dir: Path, info: steam.SteamInfo | None, is_steam: bool) -> Plan:
    system = platform.system()
    launch_option: str | None = None
    notes: list[str] = []
    if is_steam and system == "Linux":
        launch_option = LINUX_LAUNCH_OPTION
        notes.append("Linux runs Airport CEO through Proton; using the Windows build.")
    elif is_steam and system == "Darwin":
        launch_option = MAC_LAUNCH_OPTION_TEMPLATE.format(game_dir=game_dir)
    # Windows (Steam or not) needs no launch option: winhttp.dll hooks in place.
    return Plan(
        system=system,
        is_steam=is_steam,
        game_dir=game_dir,
        asset_name=_asset_for(system, is_steam),
        launch_option=launch_option,
        steam=info,
        notes=notes,
    )


def extract_zip(zip_path: Path, dest: Path, report: Reporter) -> None:
    with zipfile.ZipFile(zip_path) as zf:
        members = zf.namelist()
        # Guard against path traversal in the archive.
        dest_resolved = dest.resolve()
        for name in members:
            target = (dest / name).resolve()
            if not str(target).startswith(str(dest_resolved)):
                raise ValueError(f"Refusing to extract unsafe path: {name}")
        zf.extractall(dest)
    report(Progress(Level.OK, f"Extracted {len(members)} files into {dest}"))


def _apply_mac_permissions(game_dir: Path, report: Reporter) -> None:
    import os
    import stat

    script = game_dir / "run_bepinex.sh"
    if script.is_file():
        try:
            script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            report(Progress(Level.OK, "Made run_bepinex.sh executable."))
        except OSError as e:
            report(Progress(Level.WARN, f"Could not chmod run_bepinex.sh: {e}"))
    # Attempt to clear the Gatekeeper quarantine flag on the shipped dylibs.
    doorstop = game_dir / "doorstop_libs"
    cleared = 0
    if doorstop.is_dir():
        for dylib in doorstop.glob("*.dylib"):
            if os.system(f'xattr -d com.apple.quarantine "{dylib}" >/dev/null 2>&1') == 0:
                cleared += 1
    if cleared:
        report(Progress(Level.OK, f"Cleared quarantine flag on {cleared} .dylib file(s)."))
    else:
        report(
            Progress(
                Level.ACTION,
                "If the game won't launch, open System Settings > Privacy & Security and "
                "click 'Allow Anyway' for the two .dylib files in doorstop_libs.",
            )
        )


def apply_launch_option(plan: Plan, report: Reporter) -> None:
    """Try to auto-set the Steam launch option; fall back to guided steps."""
    if not plan.launch_option:
        return
    if not plan.steam or not plan.steam.user_config_files:
        _guided_launch_option(plan, report)
        return
    if steam.is_steam_running():
        report(
            Progress(
                Level.WARN,
                "Steam is running, so I can't safely edit its config (it would be overwritten).",
            )
        )
        _guided_launch_option(plan, report)
        return

    wrote_any = False
    for cfg in plan.steam.user_config_files:
        if steam.set_launch_options(cfg, steam.AIRPORT_CEO_APPID, plan.launch_option):
            wrote_any = True
    if wrote_any:
        report(Progress(Level.OK, f"Set Steam launch option automatically:\n    {plan.launch_option}"))
        report(Progress(Level.INFO, "It applies the next time you start Steam."))
    else:
        _guided_launch_option(plan, report)


def _guided_launch_option(plan: Plan, report: Reporter) -> None:
    report(
        Progress(
            Level.ACTION,
            "Set this launch option manually: right-click Airport CEO in Steam > Properties > "
            f"General > Launch Options, and paste:\n    {plan.launch_option}",
        )
    )


def verify_install(plan: Plan, report: Reporter) -> bool:
    bepinex = plan.game_dir / "BepInEx"
    plugins = bepinex / "plugins"
    # BepInEx creates 'plugins' lowercase; the wiki writes 'Plugins'. Accept either.
    plugins_ok = plugins.is_dir() or (bepinex / "Plugins").is_dir()
    if bepinex.is_dir():
        report(Progress(Level.OK, f"Verified: {bepinex} exists."))
    else:
        report(Progress(Level.ERROR, f"BepInEx folder not found at {bepinex} after install."))
        return False
    if not plugins_ok:
        # Not fatal — BepInEx generates it on first run.
        try:
            plugins.mkdir(parents=True, exist_ok=True)
            report(Progress(Level.INFO, "Created empty BepInEx/plugins folder for your mods."))
        except OSError:
            pass
    return True


def run_install(
    game_dir: Path,
    info: steam.SteamInfo | None,
    is_steam: bool,
    workdir: Path,
    report: Reporter,
    force: bool = False,
) -> bool:
    """Execute the full install. Returns True on success.

    ``force`` reinstalls even when the latest version is already present
    (repair). The game must be closed; Steam is best closed but not required.
    """
    plan = build_plan(game_dir, info, is_steam)

    # --- pre-flight: never write while the game holds the files open --------
    if steam.is_game_running():
        report(
            Progress(
                Level.ERROR,
                "Airport CEO is currently running. Please close the game completely, "
                "then run this installer again.",
            )
        )
        return False

    for note in plan.notes:
        report(Progress(Level.INFO, note))

    # Steam being open only blocks the automatic launch-option step (Linux/Mac).
    # It's safe to proceed; we just warn and fall back to guided instructions.
    if plan.launch_option and steam.is_steam_running():
        report(
            Progress(
                Level.WARN,
                "Steam is open. You can continue, but to let me set the launch option "
                "automatically, close Steam first. Otherwise I'll show you the option to "
                "paste in by hand at the end.",
            )
        )

    report(Progress(Level.INFO, "Checking for the latest mod loader release..."))
    release = github.fetch_latest_release()
    report(Progress(Level.OK, f"Latest release: {release.tag}"))

    # --- already installed? decide fresh install / update / up-to-date ------
    current = installed_version(game_dir)
    already = is_installed(game_dir)
    if already and not force:
        # No version marker (manual / older install): leave it alone unless they
        # explicitly ask for repair. Only re-download when we know they're behind.
        if current is None:
            report(
                Progress(
                    Level.OK,
                    "BepInEx / the mod loader is already installed. Nothing to do.",
                )
            )
            report(
                Progress(
                    Level.INFO,
                    "Tick “Reinstall / repair” if you want a fresh copy, or use Verify "
                    "to check health. Add mods by dropping .dll files into BepInEx/plugins.",
                )
            )
            return True
        if not github.is_newer(release.tag, current):
            report(
                Progress(
                    Level.OK,
                    f"You're already up to date (mod loader {current} is installed). "
                    "Nothing to do.",
                )
            )
            report(
                Progress(
                    Level.INFO,
                    "Add mods by dropping their .dll files into BepInEx/plugins. "
                    "(Tick “Reinstall / repair” to force a clean copy.)",
                )
            )
            return True
        report(Progress(Level.INFO, f"Updating mod loader {current} -> {release.tag}..."))
    elif already and force:
        report(Progress(Level.INFO, f"Reinstalling/repairing to {release.tag}..."))
    else:
        report(Progress(Level.INFO, f"Fresh install of mod loader {release.tag}."))

    asset = release.asset(plan.asset_name)
    if asset is None:
        report(Progress(Level.ERROR, f"Release {release.tag} has no asset named {plan.asset_name!r}."))
        return False

    report(Progress(Level.INFO, f"Downloading {asset.name} ({asset.size // 1024} KB)..."))
    zip_path = workdir / asset.name

    def on_progress(done: int, total: int) -> None:
        pct = (done / total * 100.0) if total else None
        report(Progress(Level.INFO, f"Downloading {asset.name}", percent=pct))

    github.download(asset, zip_path, on_progress)
    report(Progress(Level.OK, f"Downloaded {asset.name}."))

    report(Progress(Level.INFO, f"Installing into {plan.game_dir}..."))
    try:
        extract_zip(zip_path, plan.game_dir, report)
    except PermissionError:
        # Almost always the game (or an antivirus) still holding a file open.
        report(
            Progress(
                Level.ERROR,
                "Couldn't write the files — something has them locked. Make sure Airport CEO "
                "is fully closed (check the system tray) and try again.",
            )
        )
        return False

    _write_version_marker(plan.game_dir, release.tag)

    if plan.system == "Darwin":
        _apply_mac_permissions(plan.game_dir, report)

    apply_launch_option(plan, report)

    ok = verify_install(plan, report)
    if ok:
        report(Progress(Level.OK, "Done! BepInEx and the mod loader are installed."))
        report(
            Progress(
                Level.INFO,
                "Drop mod .dll files into BepInEx/plugins, then launch the game from Steam.",
            )
        )
    try:
        zip_path.unlink(missing_ok=True)
    except OSError:
        pass
    return ok


# --- uninstall -------------------------------------------------------------

def _clear_launch_option(plan: Plan, report: Reporter) -> None:
    """Remove the Steam launch option we set (surgically, per-app).

    We clear only Airport CEO's LaunchOptions rather than restoring the whole
    localconfig.vdf.bak — Steam rewrites that file constantly, so a stale backup
    would clobber unrelated settings. The .bak is left in place as a manual
    fallback.
    """
    if not plan.launch_option:
        return  # Windows never had one
    if not plan.steam or not plan.steam.user_config_files:
        report(Progress(Level.ACTION, "Clear the launch option yourself in Steam > Airport CEO > Properties."))
        return
    if steam.is_steam_running():
        report(
            Progress(
                Level.WARN,
                "Steam is open, so I can't edit its config. Close Steam and clear the launch "
                "option manually (Steam > Airport CEO > Properties > Launch Options).",
            )
        )
        return
    cleared = False
    for cfg in plan.steam.user_config_files:
        if steam.get_launch_options(cfg, steam.AIRPORT_CEO_APPID):
            if steam.set_launch_options(cfg, steam.AIRPORT_CEO_APPID, ""):
                cleared = True
    if cleared:
        report(Progress(Level.OK, "Cleared the Steam launch option."))


def run_uninstall(
    game_dir: Path,
    info: steam.SteamInfo | None,
    is_steam: bool,
    report: Reporter,
) -> bool:
    """Remove BepInEx + the mod loader and clear the launch option.

    WARNING: this removes BepInEx/plugins too, i.e. any mods the user installed.
    Callers should confirm with the user first.
    """
    if steam.is_game_running():
        report(Progress(Level.ERROR, "Airport CEO is running. Close it, then uninstall."))
        return False

    if not is_installed(game_dir):
        report(Progress(Level.WARN, "BepInEx doesn't seem to be installed here — nothing to remove."))
        # Still try to clear a stray launch option below.

    removed = 0
    for name in LOADER_DIRS:
        target = game_dir / name
        if target.is_dir():
            try:
                shutil.rmtree(target)
                removed += 1
                report(Progress(Level.OK, f"Removed {name}/"))
            except OSError as e:
                report(Progress(Level.ERROR, f"Could not remove {name}/: {e}"))
                return False
    for name in LOADER_FILES:
        target = game_dir / name
        if target.is_file():
            try:
                target.unlink()
                removed += 1
                report(Progress(Level.OK, f"Removed {name}"))
            except OSError as e:
                report(Progress(Level.WARN, f"Could not remove {name}: {e}"))

    plan = build_plan(game_dir, info, is_steam)
    _clear_launch_option(plan, report)

    if removed:
        report(Progress(Level.OK, "Uninstalled. Airport CEO is back to an unmodded state."))
    else:
        report(Progress(Level.INFO, "Nothing to remove."))
    return True


# --- verify / health -------------------------------------------------------

@dataclass
class Health:
    installed: bool
    version: str | None
    core_ok: bool          # BepInEx/core present
    loader_hook_ok: bool   # platform entry point (winhttp.dll / run_bepinex.sh)
    mods: list[str] = field(default_factory=list)
    launch_option_ok: bool | None = None  # None = not applicable (Windows)
    latest_version: str | None = None
    problems: list[str] = field(default_factory=list)


def inspect_install(game_dir: Path, info: steam.SteamInfo | None, is_steam: bool) -> Health:
    """Gather the health of an install without changing anything."""
    plan = build_plan(game_dir, info, is_steam)
    bepinex = game_dir / "BepInEx"
    installed = bepinex.is_dir()
    core_ok = (bepinex / "core").is_dir()

    if plan.system == "Darwin":
        loader_hook_ok = (game_dir / "run_bepinex.sh").is_file()
    else:  # Windows + Linux (Proton) both use winhttp.dll
        loader_hook_ok = (game_dir / "winhttp.dll").is_file()

    # 'plugins' and 'Plugins' resolve to the same folder on case-insensitive
    # filesystems (Windows/macOS), so track resolved dirs and mod names to
    # avoid double-counting.
    mod_names: set[str] = set()
    seen_dirs: set[str] = set()
    for sub in ("plugins", "Plugins"):
        pdir = bepinex / sub
        if not pdir.is_dir():
            continue
        key = str(pdir.resolve()).lower()
        if key in seen_dirs:
            continue
        seen_dirs.add(key)
        mod_names.update(p.name for p in pdir.glob("*.dll"))
    mods = sorted(mod_names)

    launch_ok: bool | None = None
    if plan.launch_option:  # Linux/Mac only
        launch_ok = False
        needle = "run_bepinex.sh" if plan.system == "Darwin" else "winhttp.dll"
        if plan.steam:
            for cfg in plan.steam.user_config_files:
                opt = steam.get_launch_options(cfg, steam.AIRPORT_CEO_APPID) or ""
                if needle in opt:
                    launch_ok = True
                    break

    latest = None
    try:
        latest = github.fetch_latest_release().tag
    except github.GitHubError:
        pass

    problems: list[str] = []
    if not installed:
        problems.append("BepInEx is not installed.")
    else:
        if not core_ok:
            problems.append("BepInEx/core is missing — install looks incomplete.")
        if not loader_hook_ok:
            hook = "run_bepinex.sh" if plan.system == "Darwin" else "winhttp.dll"
            problems.append(f"{hook} is missing — the loader won't hook into the game.")
        if launch_ok is False:
            problems.append("The Steam launch option isn't set — mods won't load until it is.")
    return Health(
        installed=installed,
        version=installed_version(game_dir),
        core_ok=core_ok,
        loader_hook_ok=loader_hook_ok,
        mods=mods,
        launch_option_ok=launch_ok,
        latest_version=latest,
        problems=problems,
    )


def report_health(h: Health, report: Reporter) -> None:
    """Print a human-readable health summary via the reporter callback."""
    if not h.installed:
        report(Progress(Level.WARN, "BepInEx is NOT installed in this folder."))
        return
    report(Progress(Level.OK, f"BepInEx installed (version: {h.version or 'unknown'})."))
    report(Progress(Level.OK if h.core_ok else Level.ERROR, f"BepInEx/core: {'present' if h.core_ok else 'MISSING'}"))
    report(
        Progress(
            Level.OK if h.loader_hook_ok else Level.ERROR,
            f"Loader hook: {'present' if h.loader_hook_ok else 'MISSING'}",
        )
    )
    if h.launch_option_ok is not None:
        report(
            Progress(
                Level.OK if h.launch_option_ok else Level.WARN,
                f"Steam launch option: {'set' if h.launch_option_ok else 'NOT set'}",
            )
        )
    if h.mods:
        report(Progress(Level.INFO, f"Installed mods ({len(h.mods)}): " + ", ".join(h.mods)))
    else:
        report(Progress(Level.INFO, "No mods in BepInEx/plugins yet."))
    if h.latest_version and h.version and h.version != h.latest_version:
        report(Progress(Level.WARN, f"A newer mod loader is available: {h.latest_version} (you have {h.version})."))
    if h.problems:
        for p in h.problems:
            report(Progress(Level.ERROR, p))
        report(Progress(Level.ACTION, "Run a Reinstall / repair to fix the problems above."))
    else:
        report(Progress(Level.OK, "Everything looks healthy."))
