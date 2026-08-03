"""One-click tkinter GUI. Standard-library only, bundles with PyInstaller.

Runs the install on a worker thread and marshals progress back to the Tk main
loop through a queue so the window never freezes.
"""

from __future__ import annotations

import queue
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from . import steam
from .cli import detect
from .core import Level, Progress, run_install

_COLORS = {
    Level.INFO: "#d6d6d6",
    Level.OK: "#7ee787",
    Level.WARN: "#f0c674",
    Level.ERROR: "#ff7b72",
    Level.ACTION: "#79c0ff",
}


class InstallerApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.q: "queue.Queue[Progress | tuple[str, object]]" = queue.Queue()
        self.game_dir: Path | None = None
        self.info: steam.SteamInfo | None = None
        self.is_steam = False
        self.worker: threading.Thread | None = None

        root.title("Airport CEO Mod Installer")
        root.configure(bg="#0d1117")
        root.geometry("640x520")
        root.minsize(560, 440)

        header = tk.Label(
            root,
            text="Airport CEO Mod Installer",
            font=("Segoe UI", 16, "bold"),
            fg="#ffffff",
            bg="#0d1117",
        )
        header.pack(pady=(16, 4))
        tk.Label(
            root,
            text="Installs BepInEx + the mod loader. One click.",
            fg="#8b949e",
            bg="#0d1117",
        ).pack()

        self.status = tk.Label(root, text="Detecting Airport CEO...", fg="#79c0ff", bg="#0d1117")
        self.status.pack(pady=(10, 6))

        btns = tk.Frame(root, bg="#0d1117")
        btns.pack()
        self.install_btn = tk.Button(
            btns,
            text="Install",
            command=self.on_install,
            font=("Segoe UI", 11, "bold"),
            bg="#238636",
            fg="white",
            activebackground="#2ea043",
            relief="flat",
            padx=24,
            pady=8,
            state="disabled",
        )
        self.install_btn.grid(row=0, column=0, padx=6)
        tk.Button(
            btns,
            text="Choose folder…",
            command=self.on_choose_folder,
            bg="#21262d",
            fg="white",
            relief="flat",
            padx=12,
            pady=8,
        ).grid(row=0, column=1, padx=6)

        self.force_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            root,
            text="Reinstall / repair (even if already up to date)",
            variable=self.force_var,
            fg="#8b949e",
            bg="#0d1117",
            activebackground="#0d1117",
            activeforeground="#d6d6d6",
            selectcolor="#0d1117",
            relief="flat",
            highlightthickness=0,
        ).pack(pady=(8, 0))

        self.progress = ttk.Progressbar(root, length=560, mode="determinate", maximum=100)
        self.progress.pack(pady=(14, 6))

        self.log = tk.Text(
            root,
            height=16,
            bg="#010409",
            fg="#d6d6d6",
            insertbackground="#d6d6d6",
            relief="flat",
            wrap="word",
            font=("Consolas", 9),
        )
        self.log.pack(fill="both", expand=True, padx=16, pady=(6, 16))
        for level, color in _COLORS.items():
            self.log.tag_configure(level.value, foreground=color)

        self.root.after(100, self._pump)
        self.root.after(200, self._detect_async)

    # --- detection ---------------------------------------------------------
    def _detect_async(self) -> None:
        def work() -> None:
            gd, info, is_steam = detect(None)
            self.q.put(("detected", (gd, info, is_steam)))

        threading.Thread(target=work, daemon=True).start()

    def _on_detected(self, gd: Path | None, info: steam.SteamInfo | None, is_steam: bool) -> None:
        self.game_dir, self.info, self.is_steam = gd, info, is_steam
        if gd:
            self.status.config(text=f"Found: {gd}", fg="#7ee787")
            self.install_btn.config(state="normal")
            self._append(Progress(Level.OK, f"Detected Airport CEO at:\n{gd}"))
            self._append(Progress(Level.INFO, f"Steam install: {is_steam}"))
        else:
            self.status.config(text="Airport CEO not found — choose the folder manually.", fg="#f0c674")
            self._append(
                Progress(Level.WARN, "Could not auto-detect the game. Click 'Choose folder…'.")
            )

    def on_choose_folder(self) -> None:
        chosen = filedialog.askdirectory(title="Select the Airport CEO game folder")
        if chosen:
            gd, info, is_steam = detect(chosen)
            self._on_detected(gd, info, is_steam)

    # --- install -----------------------------------------------------------
    def on_install(self) -> None:
        if not self.game_dir or (self.worker and self.worker.is_alive()):
            return
        self.install_btn.config(state="disabled")
        self.status.config(text="Installing…", fg="#79c0ff")
        gd, info, is_steam = self.game_dir, self.info, self.is_steam
        force = self.force_var.get()

        def work() -> None:
            def report(p: Progress) -> None:
                self.q.put(p)

            try:
                with tempfile.TemporaryDirectory(prefix="aceo-mod-") as td:
                    ok = run_install(gd, info, is_steam, Path(td), report, force=force)
                self.q.put(("done", ok))
            except Exception as e:  # surface any unexpected failure in the log
                self.q.put(Progress(Level.ERROR, f"Unexpected error: {e}"))
                self.q.put(("done", False))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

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
            self.status.config(text=f"{p.message} — {p.percent:.0f}%")
            return
        self.log.insert("end", p.message + "\n", p.level.value)
        self.log.see("end")

    def _on_done(self, ok: bool) -> None:
        self.progress["value"] = 100 if ok else self.progress["value"]
        if ok:
            self.status.config(text="Done! You can launch the game from Steam.", fg="#7ee787")
        else:
            self.status.config(text="Finished with errors — see the log above.", fg="#ff7b72")
        self.install_btn.config(state="normal")


def main() -> int:
    root = tk.Tk()
    InstallerApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
