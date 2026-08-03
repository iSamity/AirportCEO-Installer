"""Runnable without a game install: exercises VDF + planning logic.

    python -m tests.test_smoke      (from the project root)
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from installer import vdf  # noqa: E402
from installer import core  # noqa: E402
from installer import github  # noqa: E402
from installer.core import build_plan  # noqa: E402
from installer import steam  # noqa: E402

SAMPLE_LIBRARYFOLDERS = """
"libraryfolders"
{
    "0"
    {
        "path"        "C:\\\\Program Files (x86)\\\\Steam"
        "apps"
        {
            "673610"    "123456"
        }
    }
    "1"
    {
        "path"        "D:\\\\SteamLibrary"
        "apps"
        {
            "220"    "999"
        }
    }
}
"""

SAMPLE_LOCALCONFIG = """
"UserLocalConfigStore"
{
    "Software"
    {
        "Valve"
        {
            "Steam"
            {
                "apps"
                {
                    "673610"
                    {
                        "LastPlayed"    "1700000000"
                    }
                }
            }
        }
    }
}
"""


def check(name: str, cond: bool) -> None:
    print(("PASS" if cond else "FAIL"), "-", name)
    if not cond:
        raise SystemExit(1)


def test_vdf_roundtrip() -> None:
    data = vdf.loads(SAMPLE_LIBRARYFOLDERS)
    check("libraryfolders parsed", "libraryfolders" in data)
    apps = data["libraryfolders"]["0"]["apps"]  # type: ignore[index]
    check("appid 673610 present", "673610" in apps)
    # Serialize and re-parse: structure must survive.
    again = vdf.loads(vdf.dumps(data))
    check("roundtrip preserves appid", "673610" in again["libraryfolders"]["0"]["apps"])  # type: ignore[index]
    check(
        "roundtrip preserves backslash path",
        again["libraryfolders"]["1"]["path"] == "D:\\SteamLibrary",  # type: ignore[index]
    )


def test_set_launch_options(tmp: Path) -> None:
    cfg = tmp / "localconfig.vdf"
    cfg.write_text(SAMPLE_LOCALCONFIG, encoding="utf-8")
    ok = steam.set_launch_options(cfg, "673610", 'WINEDLLOVERRIDES="winhttp.dll=n,b" %command%')
    check("set_launch_options returned True", ok)
    reparsed = vdf.loads(cfg.read_text(encoding="utf-8"))
    lo = reparsed["UserLocalConfigStore"]["Software"]["Valve"]["Steam"]["apps"]["673610"]["LaunchOptions"]  # type: ignore[index]
    check("launch option written", "winhttp.dll" in lo)
    check("backup created", (tmp / "localconfig.vdf.bak").exists())


def test_plan() -> None:
    import platform

    plan = build_plan(Path("/games/Airport CEO"), None, True)
    system = platform.system()
    if system == "Windows":
        check("windows asset", plan.asset_name == "Windows-Steam.zip")
        check("windows no launch option", plan.launch_option is None)
    elif system == "Linux":
        check("linux uses windows build", plan.asset_name == "Windows-Steam.zip")
        check("linux launch option", "winhttp.dll" in (plan.launch_option or ""))
    elif system == "Darwin":
        check("mac asset", plan.asset_name == "Mac-Steam.zip")
        check("mac launch option", "run_bepinex.sh" in (plan.launch_option or ""))


def test_version_marker(tmp: Path) -> None:
    game = tmp / "Airport CEO"
    (game / "BepInEx").mkdir(parents=True)
    check("no marker initially", core.installed_version(game) is None)
    check("is_installed true once BepInEx exists", core.is_installed(game) is True)
    core._write_version_marker(game, "v1.0.6")
    check("marker reads back", core.installed_version(game) == "v1.0.6")
    check("fresh dir not installed", core.is_installed(tmp / "empty") is False)


def test_version_compare() -> None:
    check("newer patch", github.is_newer("v1.0.6", "v1.0.5") is True)
    check("older is not newer", github.is_newer("v1.0.5", "v1.0.6") is False)
    check("equal is not newer", github.is_newer("v0.1.0", "0.1.0") is False)
    check("stable beats beta", github.is_newer("v0.1.0", "0.1.0-beta") is True)
    check("beta not newer than stable", github.is_newer("v0.1.0-beta", "0.1.0") is False)
    check("minor bump", github.is_newer("v0.2.0", "0.1.9") is True)
    check("padding 0.1 vs 0.1.0", github.is_newer("v0.1", "0.1.0") is False)


def test_install_skips_when_already_present(tmp: Path) -> None:
    """Re-runs must no-op when BepInEx is already there (unless --force)."""
    game = tmp / "Airport CEO"
    (game / "BepInEx").mkdir(parents=True)
    work = tmp / "work"
    work.mkdir()
    msgs: list[str] = []

    fake = github.Release(tag="v1.0.6", assets=[])
    real_fetch = github.fetch_latest_release
    github.fetch_latest_release = lambda repo=github.REPO: fake  # type: ignore[assignment]
    try:
        # Unknown version (no marker) → nothing to do.
        ok = core.run_install(game, None, True, work, lambda p: msgs.append(p.message), force=False)
        check("unknown version skips", ok is True)
        check("unknown version says nothing to do", any("already installed" in m.lower() for m in msgs))

        # Matching marker → nothing to do.
        msgs.clear()
        core._write_version_marker(game, "v1.0.6")
        ok = core.run_install(game, None, True, work, lambda p: msgs.append(p.message), force=False)
        check("same version skips", ok is True)
        check("same version says up to date", any("up to date" in m.lower() for m in msgs))
    finally:
        github.fetch_latest_release = real_fetch  # type: ignore[assignment]


def test_uninstall(tmp: Path) -> None:
    game = tmp / "Airport CEO"
    (game / "BepInEx" / "plugins").mkdir(parents=True)
    (game / "BepInEx" / "core").mkdir(parents=True)
    (game / "winhttp.dll").write_text("x")
    (game / "doorstop_config.ini").write_text("x")
    core._write_version_marker(game, "v1.0.6")
    ok = core.run_uninstall(game, None, False, lambda p: None)
    check("uninstall returns True", ok)
    check("BepInEx removed", not (game / "BepInEx").exists())
    check("winhttp.dll removed", not (game / "winhttp.dll").exists())


if __name__ == "__main__":
    import tempfile

    test_vdf_roundtrip()
    with tempfile.TemporaryDirectory() as td:
        test_set_launch_options(Path(td))
    test_plan()
    with tempfile.TemporaryDirectory() as td:
        test_version_marker(Path(td))
    test_version_compare()
    with tempfile.TemporaryDirectory() as td:
        test_install_skips_when_already_present(Path(td))
    with tempfile.TemporaryDirectory() as td:
        test_uninstall(Path(td))
    print("\nAll smoke tests passed.")
