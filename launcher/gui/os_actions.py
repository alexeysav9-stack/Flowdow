"""OS shell helpers for opening local Flowdow folders without blocking the UI."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def open_path_in_os_explorer(target_dir: Path) -> None:
    """Opens a local directory in the OS file manager cleanly."""
    resolved = Path(target_dir)
    resolved.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        os.startfile(str(resolved))  # type: ignore[attr-defined]
        return
    if sys.platform == "darwin":
        subprocess.Popen(["open", str(resolved)], start_new_session=True)
        return
    subprocess.Popen(["xdg-open", str(resolved)], start_new_session=True)
