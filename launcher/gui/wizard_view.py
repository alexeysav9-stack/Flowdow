"""First-run mode selection wizard view ('This PC Only' vs 'Organization LAN Server')."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any

from launcher.gui.i18n import get_text
from launcher.gui.theme import THEME
from launcher.models import LauncherProfile


class ModeSelectionView(tk.Frame):
    """First-run wizard screen offering 'This PC Only' and 'Organization LAN Server' cards."""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        on_select_mode: Callable[[LauncherProfile], None],
        language: str = "ru",
    ) -> None:
        super().__init__(parent, bg=THEME["bg"])
        self._on_select_mode = on_select_mode
        self._language = language
        self._widgets: dict[str, Any] = {}
        self._build_ui()
        self.refresh_texts(language)

    def _build_card(self, parent: tk.Widget, profile: LauncherProfile, col: int) -> dict[str, Any]:
        card = tk.Frame(
            parent,
            bg=THEME["card"],
            highlightbackground=THEME["border"],
            highlightthickness=1,
            padx=18,
            pady=18,
        )
        card.grid(row=0, column=col, sticky="nsew", padx=(0, 10) if col == 0 else (10, 0))

        badge = tk.Label(
            card,
            text="",
            bg=THEME["info_bg"],
            fg=THEME["info_fg"],
            font=("Segoe UI", 8, "bold"),
            padx=8,
            pady=3,
        )
        badge.pack(anchor="w", pady=(0, 10))

        title = tk.Label(
            card,
            text="",
            bg=THEME["card"],
            fg=THEME["text"],
            font=("Segoe UI", 13, "bold"),
            wraplength=280,
            justify="left",
        )
        title.pack(anchor="w", pady=(0, 8))

        desc = tk.Label(
            card,
            text="",
            bg=THEME["card"],
            fg=THEME["muted"],
            font=("Segoe UI", 9),
            wraplength=280,
            justify="left",
        )
        desc.pack(anchor="w", fill="x", expand=True, pady=(0, 16))

        btn_style = "Primary.TButton" if profile == "desktop" else "Secondary.TButton"
        btn = ttk.Button(
            card,
            text="",
            style=btn_style,
            command=lambda p=profile: self._on_select_mode(p),
        )
        btn.pack(fill="x", side="bottom")
        return {"badge": badge, "title": title, "desc": desc, "btn": btn}

    def _build_ui(self) -> None:
        self._widgets["heading"] = tk.Label(
            self,
            text="",
            bg=THEME["bg"],
            fg=THEME["text"],
            font=("Segoe UI", 16, "bold"),
        )
        self._widgets["heading"].pack(anchor="w", pady=(4, 4))

        self._widgets["subheading"] = tk.Label(
            self,
            text="",
            bg=THEME["bg"],
            fg=THEME["muted"],
            font=("Segoe UI", 10),
        )
        self._widgets["subheading"].pack(anchor="w", pady=(0, 18))

        grid = tk.Frame(self, bg=THEME["bg"])
        grid.pack(fill="both", expand=True)
        grid.columnconfigure(0, weight=1, uniform="cards")
        grid.columnconfigure(1, weight=1, uniform="cards")
        grid.rowconfigure(0, weight=1)

        self._widgets["desktop"] = self._build_card(grid, "desktop", 0)
        self._widgets["lan"] = self._build_card(grid, "lan", 1)

    def refresh_texts(self, language: str) -> None:
        self._language = language
        self._widgets["heading"].config(text=get_text(language, "wizard_heading"))
        self._widgets["subheading"].config(text=get_text(language, "wizard_subheading"))

        for mode in ("desktop", "lan"):
            card = self._widgets[mode]
            card["badge"].config(text=get_text(language, f"card_{mode}_badge"))
            card["title"].config(text=get_text(language, f"card_{mode}_title"))
            card["desc"].config(text=get_text(language, f"card_{mode}_desc"))
            card["btn"].config(text=get_text(language, f"card_{mode}_cta"))

    def set_busy(self, busy: bool) -> None:
        state = "disabled" if busy else "normal"
        self._widgets["desktop"]["btn"].config(state=state)
        self._widgets["lan"]["btn"].config(state=state)
