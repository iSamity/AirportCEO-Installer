# Airport CEO Mod Installer

One-click installer for [BepInEx](https://github.com/BepInEx/BepInEx) + the
[AirportCEO-Mod-Loader](https://github.com/Humoresque811/AirportCEO-Mod-Loader),
for **Windows, Linux, and macOS**. It automates the manual steps from the
mod-loader wiki so players don't have to hand-extract archives and edit Steam
launch options.

## Download

Grab the file for your operating system from the
[**Releases page**](https://github.com/iSamity/AirportCEO-Installer/releases)
(newest at the top).

| Operating system | File | How to run |
|------------------|------|------------|
| **Windows** | `AirportCEO-Mod-Installer-Windows.exe` | Double-click it. |
| **macOS** | `AirportCEO-Mod-Installer-macOS.zip` | Unzip, then right-click the app â†’ **Open** (first launch only, to get past Gatekeeper). |
| **Linux** | `AirportCEO-Mod-Installer-Linux` | `chmod +x` it, then run it from a terminal or file manager. |

Then just click **Install** â€” it finds Airport CEO, downloads the mod loader,
and sets everything up. Add mods afterwards by dropping their `.dll` files into
`BepInEx/plugins/`.

### First launch: "unknown publisher" warnings

The downloads aren't code-signed (signing certificates cost money), so your OS
shows a one-time scary-looking warning. This is expected â€” here's how to get
past it:

- **Windows â€” "Windows protected your PC" (SmartScreen):**
  click **More info**, then **Run anyway**.
- **macOS â€” "cannot be opened because it is from an unidentified developer":**
  **right-click** (or Control-click) the app â†’ **Open** â†’ **Open** again. Using
  right-click â†’ Open is what makes the "Open" button appear; double-clicking
  won't.
- **Linux:** no warning; just make sure it's executable (`chmod +x`).

Prefer to verify before you run it? Each download ships with a `.sha256`
checksum file â€” see [Verifying your download](#verifying-your-download).

## What it does

1. Detects your OS and locates the Airport CEO install (parses Steam's
   `libraryfolders.vdf`; falls back to a folder picker).
2. Downloads the correct build from the mod loader's **latest** GitHub release:
   | OS | Steam | Non-Steam |
   |----|-------|-----------|
   | Windows | `Windows-Steam.zip` | `Windows-Other.zip` |
   | macOS | `Mac-Steam.zip` | `Mac-Other.zip` |
   | Linux | `Windows-Steam.zip` (runs under Proton) | â€” |
3. Extracts it into the game folder (with path-traversal protection).
4. Sets the required Steam launch option automatically, falling back to
   on-screen instructions if Steam is running or its config can't be written:
   - **Linux:** `WINEDLLOVERRIDES="winhttp.dll=n,b" %command%`
   - **macOS:** `"<game>/run_bepinex.sh" %command%` (+ `chmod +x`, clears the
     `.dylib` quarantine flag where allowed)
   - **Windows:** none needed.
5. Verifies `BepInEx/` exists and creates an empty `BepInEx/plugins/` for mods.

> **Scope:** installs the loader + BepInEx and manages that install (update,
> verify, repair, uninstall). Mods are still added by dropping their `.dll`
> files into `BepInEx/plugins/`. A curated in-app mod list is planned for v2.

### Verifying your download

Every release includes a `.sha256` file next to each download. To confirm your
file wasn't corrupted or tampered with, compare the hashes:

```powershell
# Windows (PowerShell)
(Get-FileHash .\AirportCEO-Mod-Installer-Windows.exe -Algorithm SHA256).Hash
Get-Content .\AirportCEO-Mod-Installer-Windows.exe.sha256   # should match
```

```bash
# Linux
sha256sum -c AirportCEO-Mod-Installer-Linux.sha256

# macOS
shasum -a 256 -c AirportCEO-Mod-Installer-macOS.zip.sha256
```

### Verify / repair / uninstall

- **Verify** (GUI button, or `--verify`) reports what's installed, its version,
  whether the launch option is set, and lists your mods â€” without changing
  anything.
- **Reinstall / repair** (checkbox, or `--force`) forces a clean copy.
- **Uninstall** (GUI button, or `--uninstall`) removes BepInEx + the loader and
  clears the Steam launch option. âš  This also removes mods in
  `BepInEx/plugins/`; you'll be asked to confirm.

The installer also checks GitHub on startup and tells you if a newer version of
*itself* is available (disable with `--no-update-check`).

### Running it again (update / repair)

Safe to re-run any time:

- If BepInEx is already there and you're on the latest (or the version is
  unknown, e.g. a manual install), it says **"already installed / up to date"**
  and does nothing.
- If a newer release exists *and* a previous run recorded the old version, it
  **updates** in place.
- Your installed mods in `BepInEx/plugins/` are **never touched** — the
  installer only overwrites the loader's own files, never your mods.
- **Close Airport CEO first** — the installer refuses to run while the game is
  open (the files would be locked). Steam can stay open, though closing it lets
  the installer set the launch option automatically instead of asking you to
  paste it.
- Tick **Reinstall / repair** (or `--force` on the CLI) to force a clean copy
  even when you're already up to date.

## Run from source

Requires Python 3.10+ (uses `X | None` type syntax). Standard library only â€”
no `pip install` needed to run.

```bash
# One-click GUI
python main.py

# Command line
python main.py --help
python main.py --dry-run                       # detect + show the plan
python main.py --verify                        # health check, no changes
python main.py --force                         # reinstall / repair
python main.py --uninstall                     # remove loader + mods
python main.py --game-path "D:/Games/Airport CEO"
python main.py --non-steam
```

## Build a standalone executable

PyInstaller does not cross-compile â€” run this once **per OS**:

```bash
python -m pip install pyinstaller
python build.py
# result in dist/
```

## Known manual step

On macOS, Gatekeeper approval of the two `doorstop_libs/*.dylib` files is an OS
security prompt that cannot be safely fully scripted. The installer clears the
quarantine flag when it can and otherwise tells you exactly what to click.

## Caveats

- Steam stores launch options in `localconfig.vdf`, which it **overwrites on
  exit**. Auto-editing only works while Steam is closed; otherwise the installer
  shows you the string to paste. This is expected, not a bug.
- Not affiliated with the mod loader author; it just automates their published
  install steps.
