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
) -> bool:
    """Execute the full install. Returns True on success."""
    plan = build_plan(game_dir, info, is_steam)
    for note in plan.notes:
        report(Progress(Level.INFO, note))

    report(Progress(Level.INFO, "Checking for the latest mod loader release..."))
    release = github.fetch_latest_release()
    report(Progress(Level.OK, f"Latest release: {release.tag}"))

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
    extract_zip(zip_path, plan.game_dir, report)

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
