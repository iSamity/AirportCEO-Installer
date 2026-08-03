"""One-click tkinter GUI, styled with Airport CEO's colours.

Standard-library only, bundles with PyInstaller. Runs the install on a worker
thread and marshals progress back to the Tk main loop through a queue so the
window never freezes.
"""

from __future__ import annotations

import queue
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import __version__, github, steam
from .cli import detect
from .core import (
    Level,
    Progress,
    inspect_install,
    report_health,
    run_install,
    run_uninstall,
)

# --- Airport CEO palette ---------------------------------------------------
BG = "#262626"          # window background
CARD = "#2f2f2f"        # raised surfaces (path card, buttons)
CARD_HI = "#3a3a3a"     # hover / lighter surface
LOG_BG = "#1c1c1c"      # console
PRIMARY = "#ffdd00"     # brand yellow — primary accent
PRIMARY_HOVER = "#ffe94d"
PRIMARY_DIM = "#5c5327"  # disabled primary
TEXT = "#ffffff"        # primary text (brand secondary)
MUTED = "#9e9e9e"       # secondary text
BORDER = "#454545"

_LOG_COLORS = {
    Level.INFO: "#d4d4d4",
    Level.OK: "#8ce39a",
    Level.WARN: "#ffcc4d",
    Level.ERROR: "#ff6b6b",
    Level.ACTION: PRIMARY,
}

FONT = "Segoe UI"
MONO = "Consolas"

# Explains, in plain words, exactly which folder "Choose game folder" means.
FOLDER_HELP = (
    "The Airport CEO game folder — the one containing “Airport CEO.exe”, "
    "usually\n"
    "…\\Steam\\steamapps\\common\\Airport CEO"
)


class InstallerApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.q: "queue.Queue[Progress | tuple[str, object]]" = queue.Queue()
        self.game_dir: Path | None = None
        self.info: steam.SteamInfo | None = None
        self.is_steam = False
        self.worker: threading.Thread | None = None

        root.title("Airport CEO Mod Installer")
        root.configure(bg=BG)
        root.geometry("680x600")
        root.minsize(600, 520)

        self._init_styles()

        # Root padding container.
        outer = tk.Frame(root, bg=BG)
        outer.pack(fill="both", expand=True, padx=24, pady=20)

        # --- header ---------------------------------------------------------
        head = tk.Frame(outer, bg=BG)
        head.pack(fill="x")
        tk.Label(
            head,
            text="Airport CEO",
            font=(FONT, 22, "bold"),
            fg=PRIMARY,
            bg=BG,
        ).pack(anchor="w")
        tk.Label(
            head,
            text="Mod Installer",
            font=(FONT, 22, "bold"),
            fg=TEXT,
            bg=BG,
        ).pack(anchor="w", pady=(0, 2))
        # Accent underline.
        tk.Frame(outer, bg=PRIMARY, height=3).pack(fill="x", pady=(6, 2))
        tk.Label(
            outer,
            text="Installs BepInEx and the mod loader — one click.",
            font=(FONT, 10),
            fg=MUTED,
            bg=BG,
        ).pack(anchor="w", pady=(6, 14))

        # --- game folder card ----------------------------------------------
        card = tk.Frame(outer, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        card.pack(fill="x")
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="x", padx=14, pady=12)
        tk.Label(inner, text="\U0001F4C1  Game folder", font=(FONT, 9, "bold"), fg=PRIMARY, bg=CARD).pack(anchor="w")
        self.path_label = tk.Label(
            inner,
            text="Detecting Airport CEO…",
            font=(MONO, 9),
            fg=TEXT,
            bg=CARD,
            wraplength=560,
            justify="left",
        )
        self.path_label.pack(anchor="w", pady=(4, 6))
        self.source_label = tk.Label(inner, text="", font=(FONT, 8), fg=MUTED, bg=CARD)
        self.source_label.pack(anchor="w")

        # --- action row -----------------------------------------------------
        actions = tk.Frame(outer, bg=BG)
        actions.pack(fill="x", pady=(16, 4))

        self.install_btn = tk.Button(
            actions,
            text="Install",
            command=self.on_install,
            font=(FONT, 12, "bold"),
            bg=PRIMARY_DIM,
            fg=BG,
            activebackground=PRIMARY_HOVER,
            activeforeground=BG,
            disabledforeground="#888888",
            relief="flat",
            cursor="arrow",
            padx=30,
            pady=10,
            state="disabled",
            bd=0,
        )
        self.install_btn.pack(side="left")
        self._hover(self.install_btn, PRIMARY, PRIMARY_HOVER)

        self.secondary_btns: list[tk.Button] = []
        for text, cmd in (
            ("Choose game folder…", self.on_choose_folder),
            ("Verify", self.on_verify),
            ("Uninstall", self.on_uninstall),
        ):
            b = tk.Button(
                actions,
                text=text,
                command=cmd,
                font=(FONT, 10),
                bg=CARD,
                fg=TEXT,
                activebackground=CARD_HI,
                activeforeground=TEXT,
                relief="flat",
                cursor="hand2",
                padx=16,
                pady=10,
                bd=0,
            )
            b.pack(side="left", padx=(10, 0))
            self._hover(b, CARD, CARD_HI)
            self.secondary_btns.append(b)
        self.choose_btn = self.secondary_btns[0]

        tk.Label(
            outer,
            text=FOLDER_HELP,
            font=(FONT, 8),
            fg=MUTED,
            bg=BG,
            justify="left",
        ).pack(anchor="w", pady=(6, 0))

        self.force_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            outer,
            text="Reinstall / repair (even if already up to date)",
            variable=self.force_var,
            font=(FONT, 9),
            fg=MUTED,
            bg=BG,
            activebackground=BG,
            activeforeground=TEXT,
            selectcolor=CARD,
            relief="flat",
            highlightthickness=0,
            cursor="hand2",
            bd=0,
        ).pack(anchor="w", pady=(10, 4))

        # --- progress + status ---------------------------------------------
        self.progress = ttk.Progressbar(
            outer, length=560, mode="determinate", maximum=100, style="ACEO.Horizontal.TProgressbar"
        )
        self.progress.pack(fill="x", pady=(10, 4))
        self.status = tk.Label(outer, text="", font=(FONT, 9), fg=MUTED, bg=BG, anchor="w")
        self.status.pack(fill="x")

        # --- log ------------------------------------------------------------
        log_wrap = tk.Frame(outer, bg=BORDER, highlightthickness=0)
        log_wrap.pack(fill="both", expand=True, pady=(10, 0))
        self.log = tk.Text(
            log_wrap,
            height=12,
            bg=LOG_BG,
            fg="#d4d4d4",
            insertbackground=TEXT,
            relief="flat",
            wrap="word",
            font=(MONO, 9),
            padx=12,
            pady=10,
            bd=0,
        )
        self.log.pack(fill="both", expand=True, padx=1, pady=1)
        for level, color in _LOG_COLORS.items():
            self.log.tag_configure(level.value, foreground=color)

        self.root.after(100, self._pump)
        self.root.after(200, self._detect_async)
        self.root.after(300, self._self_update_async)

    # --- styling helpers ---------------------------------------------------
    def _init_styles(self) -> None:
        style = ttk.Style()
        # 'clam' honours custom colours for the progress bar; the default
        # Windows theme ignores them.
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "ACEO.Horizontal.TProgressbar",
            troughcolor=CARD,
            background=PRIMARY,
            bordercolor=CARD,
            lightcolor=PRIMARY,
            darkcolor=PRIMARY,
            thickness=10,
        )

    def _hover(self, btn: tk.Button, normal: str, hover: str) -> None:
        def enter(_e: object) -> None:
            if str(btn["state"]) != "disabled":
                btn.config(bg=hover)

        def leave(_e: object) -> None:
            if str(btn["state"]) != "disabled":
                btn.config(bg=normal)

        btn.bind("<Enter>", enter)
        btn.bind("<Leave>", leave)

    def _enable_install(self, enabled: bool) -> None:
        if enabled:
            self.install_btn.config(state="normal", bg=PRIMARY, cursor="hand2")
        else:
            self.install_btn.config(state="disabled", bg=PRIMARY_DIM, cursor="arrow")

    # --- detection ---------------------------------------------------------
    def _detect_async(self) -> None:
        def work() -> None:
            gd, info, is_steam = detect(None)
            self.q.put(("detected", (gd, info, is_steam)))

        threading.Thread(target=work, daemon=True).start()

    def _on_detected(self, gd: Path | None, info: steam.SteamInfo | None, is_steam: bool) -> None:
        self.game_dir, self.info, self.is_steam = gd, info, is_steam
        if gd:
            self.path_label.config(text=str(gd), fg=TEXT)
            self.source_label.config(
                text="Detected automatically via Steam" if is_steam else "Selected manually"
            )
            self._enable_install(True)
            self._append(Progress(Level.OK, f"Found Airport CEO at:\n{gd}"))
        else:
            self.path_label.config(text="Not found — click “Choose game folder…”", fg="#ffcc4d")
            self.source_label.config(text="")
            self._enable_install(False)
            self._append(
                Progress(
                    Level.WARN,
                    "Could not auto-detect the game. Click “Choose game folder…” and pick "
                    "the folder that contains “Airport CEO.exe”.",
                )
            )

    def on_choose_folder(self) -> None:
        chosen = filedialog.askdirectory(
            title="Select your Airport CEO game folder (the one with 'Airport CEO.exe')"
        )
        if not chosen:
            return
        gd, info, is_steam = detect(chosen)
        # Warn if the picked folder doesn't look like the game install.
        if gd and not steam.looks_like_game_dir(gd):
            self._append(
                Progress(
                    Level.WARN,
                    "That folder doesn't look like an Airport CEO install (no “Airport CEO.exe” "
                    "found). Double-check you picked the game folder, not the Steam root.",
                )
            )
        self._on_detected(gd, info, is_steam)

    def _self_update_async(self) -> None:
        def work() -> None:
            try:
                newer = github.check_self_update(__version__)
            except Exception:
                newer = None
            if newer:
                self.q.put(
                    Progress(
                        Level.ACTION,
                        f"A newer installer is available: {newer.tag} (you have {__version__}). "
                        f"Get it from {newer.html_url or 'the Releases page'}.",
                    )
                )

        threading.Thread(target=work, daemon=True).start()

    # --- background jobs ---------------------------------------------------
    def _busy(self) -> bool:
        return self.worker is not None and self.worker.is_alive()

    def _set_busy(self, busy: bool, status: str = "") -> None:
        self._enable_install(not busy and self.game_dir is not None)
        for b in self.secondary_btns:
            b.config(state="disabled" if busy else "normal")
        if status:
            self.status.config(text=status, fg=PRIMARY)

    def _run_job(self, job, busy_status: str) -> None:
        """Run ``job(report)`` on a worker thread and report done → bool."""
        if not self.game_dir or self._busy():
            return
        self._set_busy(True, busy_status)

        def work() -> None:
            def report(p: Progress) -> None:
                self.q.put(p)

            try:
                ok = job(report)
                self.q.put(("done", bool(ok)))
            except Exception as e:  # surface any unexpected failure in the log
                self.q.put(Progress(Level.ERROR, f"Unexpected error: {e}"))
                self.q.put(("done", False))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def on_install(self) -> None:
        gd, info, is_steam = self.game_dir, self.info, self.is_steam
        force = self.force_var.get()
        busy = "Reinstalling…" if force else "Installing…"

        def job(report: object) -> bool:
            with tempfile.TemporaryDirectory(prefix="aceo-mod-") as td:
                return run_install(gd, info, is_steam, Path(td), report, force=force)  # type: ignore[arg-type]

        self._run_job(job, busy)

    def on_verify(self) -> None:
        if not self.game_dir or self._busy():
            return
        gd, info, is_steam = self.game_dir, self.info, self.is_steam

        def job(report: object) -> bool:
            report(Progress(Level.INFO, "Checking your install…"))  # type: ignore[operator]
            report_health(inspect_install(gd, info, is_steam), report)  # type: ignore[arg-type]
            return True

        self._run_job(job, "Verifying…")

    def on_uninstall(self) -> None:
        if not self.game_dir or self._busy():
            return
        if not messagebox.askyesno(
            "Uninstall mod loader?",
            "This removes BepInEx and the mod loader from:\n\n"
            f"{self.game_dir}\n\n"
            "⚠ Any mods you installed in BepInEx/plugins will also be removed.\n\n"
            "Continue?",
            icon="warning",
        ):
            return
        gd, info, is_steam = self.game_dir, self.info, self.is_steam

        def job(report: object) -> bool:
            return run_uninstall(gd, info, is_steam, report)  # type: ignore[arg-type]

        self._run_job(job, "Uninstalling…")

    # --- ui pump -----------------------------------------------------------
    def _pump(self) -> None:
        try:
            while True:
                item = self.q.get_nowait()
                if isinstance(item, Progress):
                    self._append(item)
                elif isinstance(item, tuple):
                    kind, data = item
                    if kind == "detected":
                        self._on_detected(*data)  # type: ignore[misc]
                    elif kind == "done":
                        self._on_done(bool(data))
        except queue.Empty:
            pass
        self.root.after(100, self._pump)

    def _append(self, p: Progress) -> None:
        if p.percent is not None:
            self.progress["value"] = p.percent
            self.status.config(text=f"{p.message} — {p.percent:.0f}%", fg=MUTED)
            return
        self.log.insert("end", p.message + "\n", p.level.value)
        self.log.see("end")

    def _on_done(self, ok: bool) -> None:
        self.worker = None
        self._set_busy(False)
        if ok:
            self.status.config(text="Done.", fg="#8ce39a")
        else:
            self.status.config(text="Finished with errors — see the log above.", fg="#ff6b6b")


def main() -> int:
    root = tk.Tk()
    InstallerApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
