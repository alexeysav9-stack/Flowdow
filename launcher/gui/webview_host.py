"""Optional native WebView window host (Edge WebView2 on Windows) with browser fallback."""

from __future__ import annotations

import argparse
import importlib.util
import os
import subprocess
import sys
import webbrowser
from pathlib import Path


def is_pywebview_available() -> bool:
    """Returns True when the optional pywebview package is installed."""
    return importlib.util.find_spec("webview") is not None


def open_flowdow_url(
    url: str,
    *,
    prefer_native: bool = False,
    title: str = "Flowdow",
    python_executable: Path | None = None,
    project_root: Path | None = None,
) -> str:
    """Opens Flowdow in an isolated pywebview child window or falls back to system browser."""
    if prefer_native and is_pywebview_available():
        py_exe = str(python_executable or sys.executable)
        cmd = [py_exe, "-m", "launcher.gui.webview_host", "--url", url, "--title", title]
        popen_kwargs: dict = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if project_root is not None:
            popen_kwargs["cwd"] = str(project_root)
        if os.name == "nt":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            popen_kwargs["start_new_session"] = True
        try:
            subprocess.Popen(cmd, **popen_kwargs)
            return "webview"
        except OSError:
            pass

    webbrowser.open(url)
    return "browser"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Flowdow Native WebView Window Host")
    parser.add_argument("--url", required=True, help="Target Flowdow HTTP URL")
    parser.add_argument("--title", default="Flowdow", help="Window title")
    args = parser.parse_args(argv)

    import webview  # type: ignore[import-not-found]

    webview.create_window(
        args.title,
        args.url,
        width=1280,
        height=840,
        min_size=(960, 640),
    )
    webview.start()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
