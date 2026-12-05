"""Color palette and ttk styling matching Flowdow's B2B Bootstrap interface."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

THEME = {
    "bg": "#f8fafc",
    "card": "#ffffff",
    "border": "#e2e8f0",
    "primary": "#2563eb",
    "primary_hover": "#1d4ed8",
    "dark": "#0f172a",
    "text": "#0f172a",
    "muted": "#64748b",
    "green_bg": "#dcfce7",
    "green_fg": "#15803d",
    "amber_bg": "#fef9c3",
    "amber_fg": "#a16207",
    "red_bg": "#fee2e2",
    "red_fg": "#b91c1c",
    "gray_bg": "#e2e8f0",
    "gray_fg": "#475569",
    "info_bg": "#eff6ff",
    "info_fg": "#1e40af",
}


def configure_ttk_styles(root: tk.Tk) -> None:
    """Configures consistent modern B2B styles matching Flowdow's Bootstrap theme."""
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure("Flowdow.TFrame", background=THEME["bg"])
    style.configure("Card.TFrame", background=THEME["card"], relief="solid", borderwidth=1)
    style.configure(
        "Primary.TButton",
        background=THEME["primary"],
        foreground="#ffffff",
        font=("Segoe UI", 10, "bold"),
        padding=(14, 8),
        borderwidth=0,
    )
    style.map(
        "Primary.TButton",
        background=[("active", THEME["primary_hover"]), ("disabled", "#93c5fd")],
        foreground=[("disabled", "#ffffff")],
    )
    style.configure(
        "Secondary.TButton",
        background="#ffffff",
        foreground=THEME["text"],
        font=("Segoe UI", 10),
        padding=(12, 8),
    )
    style.configure(
        "Danger.TButton",
        background="#dc2626",
        foreground="#ffffff",
        font=("Segoe UI", 10, "bold"),
        padding=(12, 8),
        borderwidth=0,
    )
    style.map("Danger.TButton", background=[("active", "#b91c1c"), ("disabled", "#fca5a5")])
