"""CLI module entrypoint for launching the Flowdow GUI (`python -m launcher.gui`)."""

from __future__ import annotations

import argparse

from launcher.gui.app import launch_gui_app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Launch Flowdow Desktop Control Center")
    parser.add_argument("--no-tray", action="store_true", help="Disable system tray icon")
    parser.add_argument(
        "--no-autostart",
        action="store_true",
        help="Open the GUI window without automatically starting the server",
    )
    args = parser.parse_args(argv)
    return launch_gui_app(enable_tray=not args.no_tray, auto_start=not args.no_autostart)


if __name__ == "__main__":
    raise SystemExit(main())
