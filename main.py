"""Entry point.

Double-clicked (no arguments) -> launches the one-click GUI.
Run with any argument -> command-line mode (see ``--help``).
"""

from __future__ import annotations

import sys


def main() -> int:
    if len(sys.argv) > 1:
        from installer.cli import main as cli_main

        return cli_main()
    try:
        from installer.gui import main as gui_main

        return gui_main()
    except Exception:
        # No display / tkinter missing -> fall back to the CLI.
        from installer.cli import main as cli_main

        return cli_main([])


if __name__ == "__main__":
    raise SystemExit(main())
