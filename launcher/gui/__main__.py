"""CLI module entrypoint for launching the Flowdow GUI (`python -m launcher.gui`)."""

from __future__ import annotations

import argparse
import ctypes
import os
import sys
import traceback
from pathlib import Path

from launcher.gui.app import launch_gui_app
from launcher.gui.settings_store import resolve_prefs_file


def _write_crash_log(exc_text: str) -> Path | None:
    try:
        crash_file = resolve_prefs_file().with_name("launcher_crash.log")
        crash_file.parent.mkdir(parents=True, exist_ok=True)
        crash_file.write_text(exc_text, encoding="utf-8")
        return crash_file
    except OSError:
        return None


def _show_native_error_dialog(msg: str) -> None:
    if (
        os.name != "nt"
        or os.getenv("PYTEST_CURRENT_TEST")
        or os.getenv("FLOWDOW_NO_DIALOGS") == "1"
    ):
        return
    try:
        ctypes.windll.user32.MessageBoxW(0, msg, "Flowdow Launcher Error", 0x10)  # type: ignore[attr-defined]
    except Exception:
        pass


def _report_fatal_error(exc: BaseException) -> None:
    exc_text = traceback.format_exc()
    crash_file = _write_crash_log(exc_text)
    if sys.stderr is not None:
        try:
            print(exc_text, file=sys.stderr)
        except OSError:
            pass
    if os.name == "nt":
        msg = f"Flowdow failed to start:\n{exc}\n"
        if crash_file is not None:
            msg += f"\nCrash log saved to:\n{crash_file}"
        _show_native_error_dialog(msg)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Launch Flowdow Desktop Control Center")
    parser.add_argument("--no-tray", action="store_true", help="Disable system tray icon")
    parser.add_argument(
        "--no-autostart",
        action="store_true",
        help="Open the GUI window without automatically starting the server",
    )
    args = parser.parse_args(argv)
    try:
        return launch_gui_app(enable_tray=not args.no_tray, auto_start=not args.no_autostart)
    except Exception as exc:
        _report_fatal_error(exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
