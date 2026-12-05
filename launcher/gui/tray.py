"""Programmatic tray icon generator and lazy pystray system tray controller."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PIL import Image, ImageDraw

from launcher.gui.i18n import get_text

_STATUS_DOT_COLORS = {
    "running": "#22c55e",
    "starting": "#f59e0b",
    "stopping": "#f59e0b",
    "error": "#ef4444",
    "stopped": "#94a3b8",
}


def build_tray_icon_image(
    *, size: int = 64, status_state: str = "stopped", show_status_dot: bool = True
) -> Image.Image:
    """Draws a crisp offline Flowdow icon badge with an optional live status indicator dot."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = max(2, size // 16)
    radius = max(6, size // 5)
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=radius,
        fill="#2563eb",
        outline="#1d4ed8",
        width=max(1, size // 32),
    )

    # Stylized stylized 'F' / document lines inside the blue badge
    stroke = max(3, size // 10)
    left = int(size * 0.30)
    right = int(size * 0.68)
    top = int(size * 0.24)
    mid = int(size * 0.48)
    bottom = int(size * 0.76)

    draw.rectangle([left, top, left + stroke, bottom], fill="#ffffff")
    draw.rectangle([left, top, right, top + stroke], fill="#ffffff")
    draw.rectangle([left, mid, int(size * 0.60), mid + stroke], fill="#ffffff")

    if not show_status_dot:
        return img

    dot_color = _STATUS_DOT_COLORS.get(status_state, "#94a3b8")
    dot_r = max(5, size // 6)
    dot_cx = size - pad - dot_r + 1
    dot_cy = size - pad - dot_r + 1
    draw.ellipse(
        [dot_cx - dot_r - 2, dot_cy - dot_r - 2, dot_cx + dot_r + 2, dot_cy + dot_r + 2],
        fill="#ffffff",
    )
    draw.ellipse(
        [dot_cx - dot_r, dot_cy - dot_r, dot_cx + dot_r, dot_cy + dot_r],
        fill=dot_color,
    )
    return img


class TrayController:
    """Manages the native OS system tray icon without importing pystray in headless environments."""

    def __init__(
        self,
        *,
        on_open_window: Callable[[], None],
        on_open_app: Callable[[], None],
        on_start_server: Callable[[], None],
        on_stop_server: Callable[[], None],
        on_backup: Callable[[], None],
        on_exit: Callable[[], None],
        language: str = "ru",
    ) -> None:
        self._on_open_window = on_open_window
        self._on_open_app = on_open_app
        self._on_start_server = on_start_server
        self._on_stop_server = on_stop_server
        self._on_backup = on_backup
        self._on_exit = on_exit
        self._language = language
        self._state = "stopped"
        self._icon: Any = None
        self._available = False

    @property
    def is_available(self) -> bool:
        return self._available

    def _build_menu(self, pystray_mod: Any) -> Any:
        lang = self._language
        running = self._state == "running"
        return pystray_mod.Menu(
            pystray_mod.MenuItem(
                get_text(lang, "tray_open_window"),
                lambda icon, item: self._on_open_window(),
                default=True,
            ),
            pystray_mod.MenuItem(
                get_text(lang, "tray_open_app"),
                lambda icon, item: self._on_open_app(),
                enabled=running,
            ),
            pystray_mod.Menu.SEPARATOR,
            pystray_mod.MenuItem(
                get_text(lang, "tray_stop_server" if running else "tray_start_server"),
                lambda icon, item: self._on_stop_server() if running else self._on_start_server(),
            ),
            pystray_mod.MenuItem(
                get_text(lang, "tray_backup"),
                lambda icon, item: self._on_backup(),
            ),
            pystray_mod.Menu.SEPARATOR,
            pystray_mod.MenuItem(
                get_text(lang, "tray_exit"),
                lambda icon, item: self._on_exit(),
            ),
        )

    def start(self) -> bool:
        """Attempts to start the background tray icon; returns False if tray is unavailable."""
        if self._icon is not None:
            return True
        try:
            import pystray  # noqa: PLC0415
        except Exception:
            self._available = False
            return False

        try:
            image = build_tray_icon_image(status_state=self._state)
            status_label = get_text(self._language, f"status_{self._state}")
            self._icon = pystray.Icon(
                "flowdow_launcher",
                image,
                get_text(self._language, "tray_tooltip", status_label),
                menu=self._build_menu(pystray),
            )
            self._icon.run_detached()
            self._available = True
            return True
        except Exception:
            self._icon = None
            self._available = False
            return False

    def update_state(self, *, state: str, language: str) -> None:
        """Refreshes tray tooltip, icon badge color, and localized menu entries."""
        self._state = state
        self._language = language
        if self._icon is None:
            return
        try:
            import pystray  # noqa: PLC0415

            status_label = get_text(language, f"status_{state}")
            self._icon.icon = build_tray_icon_image(status_state=state)
            self._icon.title = get_text(language, "tray_tooltip", status_label)
            self._icon.menu = self._build_menu(pystray)
            self._icon.update_menu()
        except Exception:
            pass

    def stop(self) -> None:
        """Stops and removes the system tray icon cleanly."""
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:
                pass
            self._icon = None
        self._available = False
