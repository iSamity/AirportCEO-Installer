"""Command-line entry point. Shared detection logic lives here too."""

from __future__ import annotations

import argparse
import platform
import sys
import tempfile
from pathlib import Path

from . import __version__, github, steam
from .core import (
    Level,
    Progress,
    inspect_install,
    report_health,
    run_install,
    run_uninstall,
)


def detect(game_path: str | None) -> tuple[Path | None, steam.SteamInfo | None, bool]:
    """Return (game_dir, steam_info, is_steam).

    If ``game_path`` is given it wins (treated as a non-Steam/manual install
    unless it happens to sit inside a detected Steam library).
    """
    info = steam.find_steam()
    if game_path:
        gd = Path(game_path).expanduser()
        is_steam = bool(info and info.game_dir and gd.resolve() == info.game_dir.resolve())
        return gd, info, is_steam
    if info and info.game_dir:
        return info.game_dir, info, True
    return None, info, False


def _print(p: Progress) -> None:
    icon = {
        Level.INFO: "  ",
        Level.OK: "[ok]",
        Level.WARN: "[! ]",
        Level.ERROR: "[XX]",
        Level.ACTION: "[>>]",
    }[p.level]
    if p.percent is not None:
        # Overwrite the same line for the download bar.
        bar = int(p.percent // 5)
        sys.stdout.write(f"\r{icon} {p.message} [{'#' * bar}{'.' * (20 - bar)}] {p.percent:5.1f}%")
        sys.stdout.flush()
        if p.percent >= 100:
            sys.stdout.write("\n")
    else:
        sys.stdout.write(f"{icon} {p.message}\n")
        sys.stdout.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="airportceo-mod-installer",
        description="Install BepInEx + the Airport CEO mod loader (Windows/Linux/Mac).",
    )
    parser.add_argument("--game-path", help="Path to the Airport CEO folder (skip auto-detect).")
    parser.add_argument(
        "--non-steam",
        action="store_true",
        help="Force the non-Steam ('Other') build even if a Steam install is found.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Detect and print the plan; don't install.")
    parser.add_argument(
        "--force",
        "--repair",
        dest="force",
        action="store_true",
        help="Reinstall even if the latest version is already installed (repair).",
    )
    parser.add_argument("--verify", action="store_true", help="Check what's installed and its health; don't change anything.")
    parser.add_argument("--uninstall", action="store_true", help="Remove BepInEx + mods and clear the launch option.")
    parser.add_argument("--no-update-check", action="store_true", help="Skip the installer self-update check.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)

    if not args.no_update_check:
        _self_update_notice()

    game_dir, info, is_steam = detect(args.game_path)
    if args.non_steam:
        is_steam = False

    if game_dir is None:
        _print(Progress(Level.ERROR, "Couldn't find the Airport CEO folder automatically."))
        _print(Progress(Level.ACTION, "Re-run with --game-path \"<path to Airport CEO>\"."))
        return 2

    _print(Progress(Level.INFO, f"OS: {platform.system()}  |  Steam install: {is_steam}"))
    _print(Progress(Level.INFO, f"Game folder: {game_dir}"))

    if args.verify:
        report_health(inspect_install(game_dir, info, is_steam), _print)
        return 0

    if args.uninstall:
        _print(Progress(Level.WARN, "This removes BepInEx AND any mods in BepInEx/plugins."))
        answer = input("Type 'yes' to uninstall: ").strip().lower()
        if answer != "yes":
            _print(Progress(Level.INFO, "Cancelled."))
            return 0
        ok = run_uninstall(game_dir, info, is_steam, _print)
        return 0 if ok else 1

    if args.dry_run:
        from .core import build_plan

        plan = build_plan(game_dir, info, is_steam)
        _print(Progress(Level.INFO, f"Would download: {plan.asset_name}"))
        if plan.launch_option:
            _print(Progress(Level.INFO, f"Would set launch option: {plan.launch_option}"))
        return 0

    with tempfile.TemporaryDirectory(prefix="aceo-mod-") as td:
        ok = run_install(game_dir, info, is_steam, Path(td), _print, force=args.force)
    return 0 if ok else 1


def _self_update_notice() -> None:
    """Print a one-line notice if a newer installer release exists."""
    newer = github.check_self_update(__version__)
    if newer:
        _print(
            Progress(
                Level.ACTION,
                f"A newer installer is available: {newer.tag} (you have {__version__}).\n"
                f"    Download it from {newer.html_url or 'the Releases page'}",
            )
        )


if __name__ == "__main__":
    raise SystemExit(main())
