"""Modal dialog for advanced PostgreSQL DB, HTTP port, and Windows Service settings."""

from __future__ import annotations

import os
import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox, ttk

from launcher.gui.controller import LauncherController
from launcher.gui.theme import THEME
from launcher.models import DatabaseConfig


class AdvancedSettingsDialog(tk.Toplevel):
    """Configures HTTP port, external PostgreSQL backend, and Windows Service/Firewall."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        controller: LauncherController,
        on_applied: Callable[[], None],
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._on_applied = on_applied

        self.title(controller.t("adv_title"))
        self.geometry("560x540")
        self.resizable(False, False)
        self.configure(bg=THEME["bg"])
        self.transient(parent)
        self.grab_set()

        db_cfg = controller.load_db_config()
        self._port_var = tk.StringVar(value=str(controller.prefs.preferred_port))
        self._backend_var = tk.StringVar(value=db_cfg.backend)
        self._pg_host_var = tk.StringVar(value=db_cfg.db_host)
        self._pg_port_var = tk.StringVar(value=str(db_cfg.db_port))
        self._pg_name_var = tk.StringVar(value=db_cfg.db_name)
        self._pg_user_var = tk.StringVar(value=db_cfg.db_user)
        self._pg_pw_var = tk.StringVar(value=db_cfg.db_password)
        self._pg_entries: list[tk.Entry] = []

        self._build_ui()
        self._sync_pg_fields_state()

    def _build_ui(self) -> None:
        body = tk.Frame(self, bg=THEME["bg"], padx=18, pady=14)
        body.pack(fill="both", expand=True)

        # --- Database section ---
        db_card = tk.Frame(
            body,
            bg=THEME["card"],
            highlightbackground=THEME["border"],
            highlightthickness=1,
            padx=14,
            pady=12,
        )
        db_card.pack(fill="x", pady=(0, 12))
        tk.Label(
            db_card,
            text=self.controller.t("adv_db_section"),
            bg=THEME["card"],
            fg=THEME["text"],
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w", pady=(0, 6))

        for val, key in (("sqlite", "adv_db_sqlite"), ("postgresql", "adv_db_postgres")):
            tk.Radiobutton(
                db_card,
                text=self.controller.t(key),
                value=val,
                variable=self._backend_var,
                bg=THEME["card"],
                fg=THEME["text"],
                activebackground=THEME["card"],
                command=self._sync_pg_fields_state,
            ).pack(anchor="w")

        pg_grid = tk.Frame(db_card, bg=THEME["card"])
        pg_grid.pack(fill="x", pady=(8, 4))
        fields = (
            ("adv_pg_host", self._pg_host_var, False),
            ("adv_pg_port", self._pg_port_var, False),
            ("adv_pg_name", self._pg_name_var, False),
            ("adv_pg_user", self._pg_user_var, False),
            ("adv_pg_password", self._pg_pw_var, True),
        )
        for idx, (label_key, var, is_secret) in enumerate(fields):
            tk.Label(
                pg_grid,
                text=self.controller.t(label_key),
                bg=THEME["card"],
                fg=THEME["muted"],
                font=("Segoe UI", 9),
                width=14,
                anchor="w",
            ).grid(row=idx, column=0, sticky="w", pady=2)
            entry = tk.Entry(
                pg_grid,
                textvariable=var,
                show="*" if is_secret else "",
                font=("Consolas", 9),
                relief="solid",
                bd=1,
            )
            entry.grid(row=idx, column=1, sticky="ew", pady=2)
            self._pg_entries.append(entry)
        pg_grid.columnconfigure(1, weight=1)

        tk.Label(
            db_card,
            text=self.controller.t("adv_pg_note"),
            bg=THEME["card"],
            fg=THEME["muted"],
            font=("Segoe UI", 8),
            wraplength=490,
            justify="left",
        ).pack(anchor="w", pady=(4, 6))

        ttk.Button(
            db_card,
            text=self.controller.t("adv_test_db"),
            style="Secondary.TButton",
            command=self._on_test_connection,
        ).pack(anchor="w")

        # --- Port & Windows Service section ---
        net_card = tk.Frame(
            body,
            bg=THEME["card"],
            highlightbackground=THEME["border"],
            highlightthickness=1,
            padx=14,
            pady=12,
        )
        net_card.pack(fill="x", pady=(0, 10))
        tk.Label(
            net_card,
            text=self.controller.t("adv_network_section"),
            bg=THEME["card"],
            fg=THEME["text"],
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w", pady=(0, 6))

        port_row = tk.Frame(net_card, bg=THEME["card"])
        port_row.pack(fill="x", pady=(0, 6))
        tk.Label(
            port_row,
            text=self.controller.t("adv_app_port"),
            bg=THEME["card"],
            fg=THEME["muted"],
            font=("Segoe UI", 9),
        ).pack(side="left", padx=(0, 8))
        tk.Entry(
            port_row,
            textvariable=self._port_var,
            width=10,
            font=("Consolas", 10),
            relief="solid",
            bd=1,
        ).pack(side="left")

        svc_status = self.controller.get_service_status()
        svc_summary = self.controller.t(
            "svc_running_auto"
            if (svc_status.installed and svc_status.start_type == "auto")
            else "svc_stopped"
            if svc_status.installed
            else "svc_not_installed"
        )
        tk.Label(
            net_card,
            text=f"{self.controller.t('lbl_service_state')} {svc_summary}",
            bg=THEME["card"],
            fg=THEME["muted"],
            font=("Segoe UI", 9),
        ).pack(anchor="w")

        if os.name == "nt" or svc_status.installed:
            svc_btns = tk.Frame(net_card, bg=THEME["card"])
            svc_btns.pack(fill="x", pady=(6, 0))
            ttk.Button(
                svc_btns,
                text=self.controller.t("btn_provision_service"),
                style="Secondary.TButton",
                command=self._on_provision_service,
            ).pack(side="left", padx=(0, 8))
            if svc_status.installed:
                ttk.Button(
                    svc_btns,
                    text=self.controller.t("btn_remove_service"),
                    style="Danger.TButton",
                    command=self._on_remove_service,
                ).pack(side="left")

        self._feedback = tk.Label(
            body, text="", bg=THEME["bg"], fg=THEME["muted"], font=("Segoe UI", 9), wraplength=510
        )
        self._feedback.pack(anchor="w", pady=(0, 10))

        footer = tk.Frame(body, bg=THEME["bg"])
        footer.pack(fill="x")
        ttk.Button(
            footer,
            text=self.controller.t("adv_save_apply"),
            style="Primary.TButton",
            command=self._on_save,
        ).pack(side="right")
        ttk.Button(
            footer,
            text=self.controller.t("adv_cancel"),
            style="Secondary.TButton",
            command=self.destroy,
        ).pack(side="right", padx=(0, 8))

    def _sync_pg_fields_state(self) -> None:
        state = "normal" if self._backend_var.get() == "postgresql" else "disabled"
        for entry in self._pg_entries:
            entry.config(state=state)

    def _collect_db_config(self) -> DatabaseConfig | None:
        backend = "postgresql" if self._backend_var.get() == "postgresql" else "sqlite"
        if backend == "sqlite":
            return DatabaseConfig(backend="sqlite")
        try:
            pg_port = int(self._pg_port_var.get().strip())
        except ValueError:
            self._show_feedback(self.controller.t("adv_invalid_port"), ok=False)
            return None
        return DatabaseConfig(
            backend="postgresql",
            db_host=self._pg_host_var.get().strip(),
            db_port=pg_port,
            db_name=self._pg_name_var.get().strip(),
            db_user=self._pg_user_var.get().strip(),
            db_password=self._pg_pw_var.get(),
        )

    def _show_feedback(self, message: str, *, ok: bool) -> None:
        self._feedback.config(
            text=message,
            fg=THEME["green_fg"] if ok else THEME["red_fg"],
        )

    def _on_test_connection(self) -> None:
        cfg = self._collect_db_config()
        if cfg is None:
            return
        res = self.controller.test_db_config(cfg)
        self._show_feedback(res.message, ok=res.ok)

    def _on_provision_service(self) -> None:
        res = self.controller.provision_lan_service()
        self._show_feedback(res.message, ok=res.ok)
        self._on_applied()

    def _on_remove_service(self) -> None:
        if not messagebox.askyesno(
            self.controller.t("confirm_remove_service_title"),
            self.controller.t("confirm_remove_service_body"),
            parent=self,
        ):
            return
        res = self.controller.remove_lan_service()
        self._show_feedback(res.message, ok=res.ok)
        self._on_applied()

    def _on_save(self) -> None:
        try:
            app_port = int(self._port_var.get().strip())
        except ValueError:
            self._show_feedback(self.controller.t("adv_invalid_port"), ok=False)
            return
        if not (1 <= app_port <= 65535):
            self._show_feedback(self.controller.t("adv_invalid_port"), ok=False)
            return

        cfg = self._collect_db_config()
        if cfg is None:
            return
        res = self.controller.apply_advanced_settings(preferred_port=app_port, db_config=cfg)
        self._show_feedback(res.message, ok=res.ok)
        if res.ok:
            self._on_applied()
            self.destroy()
