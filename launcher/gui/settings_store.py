"""Persistent user preferences for the Flowdow GUI launcher."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from launcher.models import LauncherProfile
from launcher.network import DEFAULT_PORT

OpenMode = Literal["browser", "webview"]
LauncherLanguage = Literal["ru", "en"]


@dataclass(slots=True)
class LauncherPreferences:
    """User-configurable preferences persisted across GUI launcher sessions."""

    mode_selected: bool = False
    profile: LauncherProfile = "desktop"
    language: LauncherLanguage = "ru"
    preferred_port: int = DEFAULT_PORT
    open_mode: OpenMode = "browser"
    minimize_to_tray: bool = True
    custom_data_dir: str | None = None


def resolve_prefs_file(project_root: Path | None = None) -> Path:
    """Returns the OS-standard path for storing Flowdow GUI launcher preferences."""
    explicit = os.getenv("FLOWDOW_LAUNCHER_PREFS", "").strip()
    if explicit:
        return Path(explicit)

    if os.name == "nt":
        base = Path(os.getenv("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return base / "Flowdow" / "launcher_prefs.json"

    xdg_cfg = Path(os.getenv("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return xdg_cfg / "flowdow" / "launcher_prefs.json"


class LauncherPrefsStore:
    """Loads and atomically saves LauncherPreferences JSON on disk."""

    def __init__(self, prefs_path: Path | None = None) -> None:
        self.prefs_path = Path(prefs_path) if prefs_path is not None else resolve_prefs_file()

    def load(self) -> LauncherPreferences:
        """Loads persisted preferences, falling back safely to defaults on missing/invalid JSON."""
        if not self.prefs_path.is_file():
            return LauncherPreferences()
        try:
            raw = json.loads(self.prefs_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return LauncherPreferences()
        if not isinstance(raw, dict):
            return LauncherPreferences()

        profile = raw.get("profile", "desktop")
        if profile not in ("desktop", "lan"):
            profile = "desktop"

        language = raw.get("language", "ru")
        if language not in ("ru", "en"):
            language = "ru"

        open_mode = raw.get("open_mode", "browser")
        if open_mode not in ("browser", "webview"):
            open_mode = "browser"

        try:
            port = int(raw.get("preferred_port", DEFAULT_PORT))
        except (TypeError, ValueError):
            port = DEFAULT_PORT
        if not (1 <= port <= 65535):
            port = DEFAULT_PORT

        custom_dir_raw = raw.get("custom_data_dir")
        custom_data_dir = (
            str(custom_dir_raw).strip()
            if isinstance(custom_dir_raw, str) and custom_dir_raw.strip()
            else None
        )

        return LauncherPreferences(
            mode_selected=bool(raw.get("mode_selected", False)),
            profile=profile,
            language=language,
            preferred_port=port,
            open_mode=open_mode,
            minimize_to_tray=bool(raw.get("minimize_to_tray", True)),
            custom_data_dir=custom_data_dir,
        )

    def save(self, prefs: LauncherPreferences) -> Path:
        """Atomically persists LauncherPreferences to disk."""
        self.prefs_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.prefs_path.with_name(f"{self.prefs_path.name}.tmp.{os.getpid()}")
        tmp_path.write_text(
            json.dumps(asdict(prefs), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp_path, self.prefs_path)
        return self.prefs_path
