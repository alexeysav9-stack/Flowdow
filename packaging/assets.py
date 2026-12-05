"""Programmatic icon asset generator for Flowdow Windows shortcuts and installer."""

from __future__ import annotations

from pathlib import Path

from launcher.gui.tray import build_tray_icon_image

ICO_SIZES: tuple[tuple[int, int], ...] = (
    (16, 16),
    (24, 24),
    (32, 32),
    (48, 48),
    (64, 64),
    (128, 128),
    (256, 256),
)


def generate_flowdow_ico(output_path: Path) -> Path:
    """Renders a crisp multi-resolution Windows .ico badge matching the Flowdow tray emblem."""
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    master = build_tray_icon_image(size=256, status_state="running", show_status_dot=False)
    master.save(dest, format="ICO", sizes=list(ICO_SIZES))
    return dest
