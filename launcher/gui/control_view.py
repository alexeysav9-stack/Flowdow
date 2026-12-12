"""Main control panel view displaying pinned primary actions and scrollable status/tools."""

from __future__ import annotations

import os
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any

from launcher.gui.i18n import get_text
from launcher.gui.service_actions import format_service_summary
from launcher.gui.theme import THEME
from launcher.gui.webview_host import is_pywebview_available
from launcher.models import RuntimeStatus, ServiceStatus


class ControlPanelView(tk.Frame):
    """Main control panel keeping primary actions pinned above a scrollable body."""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        on_open_app: Callable[[], None],
        on_toggle_server: Callable[[], None],
        on_restart: Callable[[], None],
        on_copy_lan_link: Callable[[], None],
        on_copy_token: Callable[[], None],
        on_create_backup: Callable[[], None],
        on_restore_backup: Callable[[], None],
        on_open_data: Callable[[], None],
        on_open_logs: Callable[[], None],
        on_switch_mode: Callable[[], None],
        on_show_diagnostics: Callable[[], None],
        on_toggle_native_window: Callable[[bool], None],
        on_toggle_minimize_tray: Callable[[bool], None],
        on_open_advanced: Callable[[], None] | None = None,
        on_provision_service: Callable[[], None] | None = None,
        language: str = "ru",
    ) -> None:
        super().__init__(parent, bg=THEME["bg"])
        self._language = language
        self._busy = False
        self._native_var = tk.BooleanVar(value=False)
        self._tray_var = tk.BooleanVar(value=True)
        self._lan_url_var = tk.StringVar(value="")
        self._token_var = tk.StringVar(value="")
        self._callbacks = {
            "open_app": on_open_app,
            "toggle": on_toggle_server,
            "restart": on_restart,
            "copy_link": on_copy_lan_link,
            "copy_token": on_copy_token,
            "backup": on_create_backup,
            "restore": on_restore_backup,
            "open_data": on_open_data,
            "open_logs": on_open_logs,
            "switch_mode": on_switch_mode,
            "diagnostics": on_show_diagnostics,
            "native_toggle": on_toggle_native_window,
            "tray_toggle": on_toggle_minimize_tray,
            "advanced": on_open_advanced or (lambda: None),
            "provision_service": on_provision_service or (lambda: None),
        }
        self._widgets: dict[str, Any] = {}
        self._focus_bound_widgets: list[tk.Widget] = []
        self._entry_widgets: set[Any] = set()

        self._build_pinned_action_bar()
        self._build_scrollable_container()
        self._build_status_card(self._scroll_body)
        self._build_tools_card(self._scroll_body)
        self._build_options_footer(self._scroll_body)
        self._bind_scroll_and_focus_handlers()

    def _build_pinned_action_bar(self) -> None:
        """Builds the always-visible pinned status strip and primary server controls."""
        self._pinned_bar = tk.Frame(
            self,
            bg=THEME["card"],
            highlightbackground=THEME["border"],
            highlightthickness=1,
            padx=16,
            pady=12,
        )
        self._pinned_bar.pack(side="top", fill="x", pady=(0, 10))

        top_row = tk.Frame(self._pinned_bar, bg=THEME["card"])
        top_row.pack(fill="x", pady=(0, 10))
        self._widgets["lbl_status"] = tk.Label(
            top_row, text="", bg=THEME["card"], fg=THEME["muted"], font=("Segoe UI", 9, "bold")
        )
        self._widgets["lbl_status"].pack(side="left", padx=(0, 8))
        self._widgets["status_badge"] = tk.Label(
            top_row, text="", font=("Segoe UI", 9, "bold"), padx=10, pady=3
        )
        self._widgets["status_badge"].pack(side="left")
        self._widgets["btn_switch_mode"] = ttk.Button(
            top_row, text="", style="Secondary.TButton", command=self._callbacks["switch_mode"]
        )
        self._widgets["btn_switch_mode"].pack(side="right")

        actions = tk.Frame(self._pinned_bar, bg=THEME["card"])
        actions.pack(fill="x")
        for key, style, cb_key in (
            ("btn_open_app", "Primary.TButton", "open_app"),
            ("btn_toggle", "Secondary.TButton", "toggle"),
            ("btn_restart", "Secondary.TButton", "restart"),
        ):
            btn = ttk.Button(actions, text="", style=style, command=self._callbacks[cb_key])
            btn.pack(side="left", padx=(0, 8))
            self._widgets[key] = btn

    def _build_scrollable_container(self) -> None:
        """Builds the scrollable region hosting secondary cards so actions never clip."""
        self._scroll_container = tk.Frame(self, bg=THEME["bg"])
        self._scroll_container.pack(side="top", fill="both", expand=True)

        self._scrollbar = ttk.Scrollbar(self._scroll_container, orient="vertical")
        self._scrollbar.pack(side="right", fill="y", padx=(6, 0))

        self._canvas = tk.Canvas(
            self._scroll_container,
            bg=THEME["bg"],
            highlightthickness=0,
            bd=0,
            takefocus=0,
            yscrollcommand=self._scrollbar.set,
        )
        self._canvas.pack(side="left", fill="both", expand=True)
        self._scrollbar.config(command=self._canvas.yview)

        self._scroll_body = tk.Frame(self._canvas, bg=THEME["bg"])
        self._scroll_window_id = self._canvas.create_window(
            (0, 0), window=self._scroll_body, anchor="nw"
        )

    def _build_status_card(self, parent: tk.Frame) -> None:
        card = tk.Frame(
            parent,
            bg=THEME["card"],
            highlightbackground=THEME["border"],
            highlightthickness=1,
            padx=16,
            pady=12,
        )
        card.pack(fill="x", pady=(0, 10))

        for key, lbl_font, val_font in (
            ("mode", ("Segoe UI", 9), ("Segoe UI", 9, "bold")),
            ("local_url", ("Segoe UI", 9), ("Consolas", 10)),
        ):
            row = tk.Frame(card, bg=THEME["card"])
            row.pack(fill="x", pady=(0, 4))
            self._widgets[f"lbl_{key}"] = tk.Label(
                row, text="", bg=THEME["card"], fg=THEME["muted"], font=lbl_font
            )
            self._widgets[f"lbl_{key}"].pack(side="left", padx=(0, 6))
            self._widgets[f"val_{key}"] = tk.Label(
                row, text="—", bg=THEME["card"], fg=THEME["text"], font=val_font, justify="left"
            )
            self._widgets[f"val_{key}"].pack(side="left", anchor="w")

        self._build_lan_and_token_boxes(card)
        self._widgets["err_box"] = tk.Label(
            card,
            text="",
            bg=THEME["red_bg"],
            fg=THEME["red_fg"],
            font=("Segoe UI", 9),
            wraplength=540,
            justify="left",
            anchor="w",
            padx=10,
            pady=8,
        )

    def _build_lan_and_token_boxes(self, card: tk.Frame) -> None:
        self._widgets["lan_box"] = tk.Frame(card, bg=THEME["info_bg"], padx=12, pady=10)
        self._widgets["lbl_lan_url"] = tk.Label(
            self._widgets["lan_box"],
            text="",
            bg=THEME["info_bg"],
            fg=THEME["info_fg"],
            font=("Segoe UI", 9, "bold"),
        )
        self._widgets["lbl_lan_url"].pack(anchor="w")

        lan_row = tk.Frame(self._widgets["lan_box"], bg=THEME["info_bg"])
        lan_row.pack(fill="x", pady=(4, 4))
        lan_entry = tk.Entry(
            lan_row,
            textvariable=self._lan_url_var,
            state="readonly",
            font=("Consolas", 10, "bold"),
            readonlybackground="#ffffff",
            fg=THEME["text"],
            relief="solid",
            bd=1,
        )
        lan_entry.pack(side="left", fill="x", expand=True, padx=(0, 8), ipady=4)
        self._focus_bound_widgets.append(lan_entry)
        self._entry_widgets.add(lan_entry)

        self._widgets["btn_copy_link"] = ttk.Button(
            lan_row, text="", style="Primary.TButton", command=self._callbacks["copy_link"]
        )
        self._widgets["btn_copy_link"].pack(side="right")
        self._focus_bound_widgets.append(self._widgets["btn_copy_link"])

        self._widgets["lan_notice"] = tk.Label(
            self._widgets["lan_box"],
            text="",
            bg=THEME["info_bg"],
            fg=THEME["info_fg"],
            font=("Segoe UI", 8),
            wraplength=520,
            justify="left",
            anchor="w",
        )
        self._widgets["lan_notice"].pack(anchor="w", fill="x")

        self._widgets["service_row"] = tk.Frame(self._widgets["lan_box"], bg=THEME["info_bg"])
        self._widgets["val_service"] = tk.Label(
            self._widgets["service_row"],
            text="",
            bg=THEME["info_bg"],
            fg=THEME["info_fg"],
            font=("Segoe UI", 8, "bold"),
            wraplength=340,
            justify="left",
            anchor="w",
        )
        self._widgets["val_service"].pack(side="left", fill="x", expand=True, padx=(0, 8))
        self._widgets["btn_service_setup"] = ttk.Button(
            self._widgets["service_row"],
            text="",
            style="Secondary.TButton",
            command=self._callbacks["provision_service"],
        )
        self._focus_bound_widgets.append(self._widgets["btn_service_setup"])

        self._widgets["token_box"] = tk.Frame(card, bg=THEME["amber_bg"], padx=12, pady=8)
        tok_top = tk.Frame(self._widgets["token_box"], bg=THEME["amber_bg"])
        tok_top.pack(fill="x")
        self._widgets["lbl_token"] = tk.Label(
            tok_top,
            text="",
            bg=THEME["amber_bg"],
            fg=THEME["amber_fg"],
            font=("Segoe UI", 9, "bold"),
        )
        self._widgets["lbl_token"].pack(side="left")
        self._widgets["btn_copy_token"] = ttk.Button(
            tok_top, text="", style="Secondary.TButton", command=self._callbacks["copy_token"]
        )
        self._widgets["btn_copy_token"].pack(side="right")
        self._focus_bound_widgets.append(self._widgets["btn_copy_token"])

        token_entry = tk.Entry(
            self._widgets["token_box"],
            textvariable=self._token_var,
            state="readonly",
            font=("Consolas", 10),
            readonlybackground="#ffffff",
            fg=THEME["text"],
            relief="solid",
            bd=1,
        )
        token_entry.pack(fill="x", pady=(4, 2), ipady=2)
        self._focus_bound_widgets.append(token_entry)
        self._entry_widgets.add(token_entry)

        self._widgets["token_hint"] = tk.Label(
            self._widgets["token_box"],
            text="",
            bg=THEME["amber_bg"],
            fg=THEME["amber_fg"],
            font=("Segoe UI", 8),
            wraplength=520,
            justify="left",
            anchor="w",
        )
        self._widgets["token_hint"].pack(anchor="w", fill="x")

    def _build_tools_card(self, parent: tk.Frame) -> None:
        tools = tk.Frame(
            parent,
            bg=THEME["card"],
            highlightbackground=THEME["border"],
            highlightthickness=1,
            padx=16,
            pady=12,
        )
        tools.pack(fill="x", pady=(0, 10))

        grid_frame = tk.Frame(tools, bg=THEME["card"])
        grid_frame.pack(fill="x")
        grid_frame.columnconfigure(0, weight=1, uniform="tools_col")
        grid_frame.columnconfigure(1, weight=1, uniform="tools_col")

        button_grid = (
            ("btn_backup", "backup", 0, 0),
            ("btn_restore", "restore", 0, 1),
            ("btn_open_data", "open_data", 1, 0),
            ("btn_open_logs", "open_logs", 1, 1),
            ("btn_diagnostics", "diagnostics", 2, 0),
            ("btn_advanced", "advanced", 2, 1),
        )
        for key, cb_key, row_idx, col_idx in button_grid:
            btn = ttk.Button(
                grid_frame,
                text="",
                style="Secondary.TButton",
                command=self._callbacks[cb_key],
            )
            pad_x = (0, 6) if col_idx == 0 else (6, 0)
            pad_y = (0, 8) if row_idx < 2 else (0, 0)
            btn.grid(row=row_idx, column=col_idx, sticky="ew", padx=pad_x, pady=pad_y)
            self._widgets[key] = btn
            self._focus_bound_widgets.append(btn)

        self._widgets["pg_hint"] = tk.Label(
            tools,
            text="",
            bg=THEME["card"],
            fg=THEME["muted"],
            font=("Segoe UI", 8),
            wraplength=520,
            justify="left",
            anchor="w",
        )

    def _build_options_footer(self, parent: tk.Frame) -> None:
        opts = tk.Frame(parent, bg=THEME["bg"])
        opts.pack(fill="x", pady=(0, 6))
        self._widgets["chk_tray"] = tk.Checkbutton(
            opts,
            text="",
            variable=self._tray_var,
            bg=THEME["bg"],
            fg=THEME["text"],
            activebackground=THEME["bg"],
            font=("Segoe UI", 9),
            justify="left",
            anchor="w",
            command=lambda: self._callbacks["tray_toggle"](self._tray_var.get()),
        )
        self._widgets["chk_tray"].pack(anchor="w", fill="x")
        self._focus_bound_widgets.append(self._widgets["chk_tray"])

        self._widgets["chk_native"] = tk.Checkbutton(
            opts,
            text="",
            variable=self._native_var,
            bg=THEME["bg"],
            fg=THEME["text"],
            activebackground=THEME["bg"],
            font=("Segoe UI", 9),
            justify="left",
            anchor="w",
            command=lambda: self._callbacks["native_toggle"](self._native_var.get()),
        )
        if is_pywebview_available():
            self._widgets["chk_native"].pack(anchor="w", fill="x")
        self._focus_bound_widgets.append(self._widgets["chk_native"])

        self._widgets["lbl_data_dir"] = tk.Label(
            opts,
            text="",
            bg=THEME["bg"],
            fg=THEME["muted"],
            font=("Segoe UI", 8),
            wraplength=520,
            justify="left",
            anchor="w",
        )
        self._widgets["lbl_data_dir"].pack(anchor="w", fill="x", pady=(6, 0))

    def _bind_scroll_and_focus_handlers(self) -> None:
        self._canvas.bind("<Configure>", self._on_canvas_configure)
        self._scroll_body.bind("<Configure>", self._on_body_configure)

        for widget in self._focus_bound_widgets:
            widget.bind("<FocusIn>", self._on_child_focus_in, add="+")
            if widget not in self._entry_widgets:
                widget.bind("<Prior>", lambda _e: self._scroll_pages(-1), add="+")
                widget.bind("<Next>", lambda _e: self._scroll_pages(1), add="+")

        top = self.winfo_toplevel()
        top.bind("<MouseWheel>", self._on_mousewheel, add="+")
        top.bind("<Button-4>", self._on_mousewheel, add="+")
        top.bind("<Button-5>", self._on_mousewheel, add="+")

    def _on_canvas_configure(self, event: tk.Event[Any]) -> None:
        inner_width = max(int(getattr(event, "width", 560)), 320)
        try:
            self._canvas.itemconfigure(self._scroll_window_id, width=inner_width)
        except tk.TclError:
            return
        wrap_wide = max(inner_width - 56, 220)
        wrap_split = max(inner_width - 240, 180)
        for key in ("err_box", "lan_notice", "token_hint", "pg_hint", "lbl_data_dir"):
            self._widgets[key].config(wraplength=wrap_wide)
        self._widgets["val_service"].config(wraplength=wrap_split)
        self._update_scrollregion()

    def _on_body_configure(self, _event: tk.Event[Any] | None = None) -> None:
        self._update_scrollregion()

    def _update_scrollregion(self) -> None:
        try:
            bbox = self._canvas.bbox("all")
            if bbox is not None:
                self._canvas.configure(scrollregion=bbox)
        except tk.TclError:
            pass

    def _is_scroll_descendant(self, widget: Any) -> bool:
        current = widget
        while current is not None:
            if current is self._scroll_container or current is self._canvas:
                return True
            current = getattr(current, "master", None)
        return False

    def _on_mousewheel(self, event: tk.Event[Any]) -> str | None:
        try:
            if not self.winfo_exists() or not self.winfo_ismapped():
                return None
        except tk.TclError:
            return None
        if not self._is_scroll_descendant(getattr(event, "widget", None)):
            return None

        bbox = self._canvas.bbox("all")
        canvas_height = int(self._canvas.winfo_height() or 0)
        if not bbox or (bbox[3] - bbox[1]) <= canvas_height:
            return None

        event_num = getattr(event, "num", None)
        if event_num == 4:
            units = -2
        elif event_num == 5:
            units = 2
        else:
            delta = int(getattr(event, "delta", 0) or 0)
            if delta == 0:
                return None
            units = -int(delta / 120) if abs(delta) >= 120 else (-1 if delta > 0 else 1)

        self._canvas.yview_scroll(units, "units")
        return "break"

    def _scroll_pages(self, direction: int) -> str | None:
        bbox = self._canvas.bbox("all")
        canvas_height = int(self._canvas.winfo_height() or 0)
        if not bbox or (bbox[3] - bbox[1]) <= canvas_height:
            return None
        self._canvas.yview_scroll(direction, "pages")
        return "break"

    def _on_child_focus_in(self, event: tk.Event[Any]) -> None:
        widget = getattr(event, "widget", None)
        if widget is not None:
            self.scroll_widget_into_view(widget)

    def scroll_widget_into_view(self, widget: Any) -> None:
        """Scrolls the secondary container vertically so the focused child stays visible."""
        try:
            self._canvas.update_idletasks()
            bbox = self._canvas.bbox("all")
            if not bbox:
                return
            total_height = max(int(bbox[3] - bbox[1]), 1)
            canvas_height = max(int(self._canvas.winfo_height() or 0), 1)
            if total_height <= canvas_height:
                return

            body_top = int(self._scroll_body.winfo_rooty())
            w_top = int(widget.winfo_rooty()) - body_top
            w_bottom = w_top + max(int(widget.winfo_height() or 0), 24)

            top_frac, bot_frac = self._canvas.yview()
            vis_top = top_frac * total_height
            vis_bottom = bot_frac * total_height

            if w_top < vis_top + 8:
                target_top = max(w_top - 12, 0)
                self._canvas.yview_moveto(target_top / total_height)
            elif w_bottom > vis_bottom - 8:
                target_top = max(w_bottom - canvas_height + 12, 0)
                self._canvas.yview_moveto(min(target_top / total_height, 1.0))
        except tk.TclError:
            pass

    def update_view(
        self,
        *,
        status: RuntimeStatus,
        language: str,
        open_mode: str,
        minimize_to_tray: bool,
        team_url: str | None,
        setup_token: str | None,
        busy_label: str | None = None,
        service_status: ServiceStatus | None = None,
    ) -> None:
        self._language = language
        self._busy = busy_label is not None
        self._native_var.set(open_mode == "webview")
        self._tray_var.set(minimize_to_tray)

        label_map = {
            "lbl_status": "lbl_status",
            "lbl_mode": "lbl_mode",
            "lbl_local_url": "lbl_local_url",
            "btn_switch_mode": "btn_switch_mode",
            "btn_open_app": "btn_open_app",
            "btn_restart": "btn_restart",
            "btn_copy_link": "btn_copy_link",
            "btn_copy_token": "btn_copy_token",
            "btn_backup": "btn_backup",
            "btn_restore": "btn_restore",
            "btn_open_data": "btn_open_data",
            "btn_open_logs": "btn_open_logs",
            "btn_diagnostics": "btn_diagnostics",
            "btn_advanced": "btn_advanced_settings",
            "btn_service_setup": "btn_provision_service",
            "chk_tray": "chk_minimize_tray",
            "chk_native": "chk_native_window",
        }
        for widget_key, msg_key in label_map.items():
            self._widgets[widget_key].config(text=get_text(language, msg_key))
        self._widgets["lbl_data_dir"].config(
            text=f"{get_text(language, 'lbl_data_dir')} {status.data_dir}"
        )

        if busy_label:
            badge_text, bg, fg = busy_label, THEME["amber_bg"], THEME["amber_fg"]
        elif status.state == "running":
            badge_text = get_text(language, "status_running")
            bg, fg = THEME["green_bg"], THEME["green_fg"]
        elif status.state == "error":
            badge_text = get_text(language, "status_error")
            bg, fg = THEME["red_bg"], THEME["red_fg"]
        else:
            badge_text = get_text(language, "status_stopped")
            bg, fg = THEME["gray_bg"], THEME["gray_fg"]

        self._widgets["status_badge"].config(text=badge_text, bg=bg, fg=fg)
        self._widgets["val_mode"].config(
            text=get_text(
                language, "mode_lan_short" if status.profile == "lan" else "mode_desktop_short"
            )
        )
        self._widgets["val_local_url"].config(text=status.local_url or "—")

        is_running = status.state == "running"
        self._widgets["btn_toggle"].config(
            text=get_text(language, "btn_stop" if is_running else "btn_start"),
            style="Danger.TButton" if is_running else "Secondary.TButton",
        )

        if status.profile == "lan" and is_running and team_url:
            self._lan_url_var.set(team_url)
            self._widgets["lbl_lan_url"].config(text=get_text(language, "lbl_lan_url"))
            self._widgets["lan_notice"].config(
                text=get_text(language, "lan_http_notice", status.port or 8000)
            )
            if service_status is not None and (os.name == "nt" or service_status.installed):
                summary = format_service_summary(
                    service_status, lambda k, *a: get_text(language, k, *a)
                )
                self._widgets["val_service"].config(
                    text=f"{get_text(language, 'lbl_service_state')} {summary}"
                )
                if not (service_status.installed and service_status.firewall_configured):
                    self._widgets["btn_service_setup"].pack(side="right")
                else:
                    self._widgets["btn_service_setup"].pack_forget()
                self._widgets["service_row"].pack(fill="x", pady=(6, 0))
            else:
                self._widgets["service_row"].pack_forget()
            self._widgets["lan_box"].pack(fill="x", pady=(8, 4))
        else:
            self._widgets["lan_box"].pack_forget()

        if status.profile == "lan" and is_running and setup_token:
            self._token_var.set(setup_token)
            self._widgets["lbl_token"].config(text=get_text(language, "lbl_setup_token"))
            self._widgets["token_hint"].config(text=get_text(language, "setup_token_hint"))
            self._widgets["token_box"].pack(fill="x", pady=(6, 4))
        else:
            self._widgets["token_box"].pack_forget()

        if status.last_error:
            self._widgets["err_box"].config(text=status.last_error[-450:])
            self._widgets["err_box"].pack(fill="x", pady=(8, 0))
        else:
            self._widgets["err_box"].pack_forget()

        is_pg = status.database_backend == "postgresql"
        if is_pg:
            self._widgets["pg_hint"].config(text=get_text(language, "pg_backup_disabled_hint"))
            self._widgets["pg_hint"].pack(anchor="w", fill="x", pady=(8, 0))
        else:
            self._widgets["pg_hint"].pack_forget()

        btn_state = "disabled" if self._busy else "normal"
        for btn_key in (
            "btn_open_app",
            "btn_toggle",
            "btn_restart",
            "btn_switch_mode",
            "btn_advanced",
            "btn_service_setup",
        ):
            self._widgets[btn_key].config(state=btn_state)
        backup_state = "disabled" if (self._busy or is_pg) else "normal"
        self._widgets["btn_backup"].config(state=backup_state)
        self._widgets["btn_restore"].config(state=backup_state)

        self.after_idle(self._update_scrollregion)
