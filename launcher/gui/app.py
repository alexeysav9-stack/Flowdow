"""Main Tkinter window, background worker dispatch, and system tray orchestration."""

from __future__ import annotations

import threading
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from launcher.gui.advanced_dialog import AdvancedSettingsDialog
from launcher.gui.controller import ActionResult, LauncherController
from launcher.gui.i18n import get_text
from launcher.gui.single_instance import SingleInstanceGuard
from launcher.gui.theme import THEME, configure_ttk_styles
from launcher.gui.tray import TrayController, build_tray_icon_image
from launcher.gui.views import ControlPanelView, ModeSelectionView
from launcher.models import LauncherProfile, RuntimeStatus


class FlowdowLauncherApp:
    """Desktop GUI application wrapping Flowdow's runtime, tray icon, and backup actions."""

    def __init__(
        self,
        *,
        project_root: Path,
        controller: LauncherController | None = None,
        enable_tray: bool = True,
        auto_start: bool = True,
    ) -> None:
        self.project_root = Path(project_root).resolve()
        self.controller = controller or LauncherController(project_root=self.project_root)
        self._enable_tray = enable_tray
        self._busy_label: str | None = None
        self._exiting = False
        self._poll_job: str | None = None
        self._window_icon_ref: Any = None

        self.root = tk.Tk()
        configure_ttk_styles(self.root)
        self.root.configure(bg=THEME["bg"])
        self.root.geometry("760x700")
        self.root.minsize(680, 620)
        self.root.protocol("WM_DELETE_WINDOW", self._on_window_close)

        self._apply_window_icon()
        self._build_shell()

        self.tray = TrayController(
            on_open_window=lambda: self._dispatch_ui(self.show_window),
            on_open_app=lambda: self._run_async(self.controller.open_app),
            on_start_server=lambda: self._run_async(
                self.controller.start_server, busy_key="status_starting"
            ),
            on_stop_server=lambda: self._run_async(
                self.controller.stop_server, busy_key="status_stopping"
            ),
            on_backup=lambda: self._dispatch_ui(self._handle_create_backup),
            on_exit=lambda: self._dispatch_ui(self.exit_app),
            language=self.controller.prefs.language,
        )
        if self._enable_tray:
            self.tray.start()

        self._render_active_screen()
        if (
            auto_start
            and self.controller.prefs.mode_selected
            and self.controller.refresh_status().state == "stopped"
        ):
            self._run_async(self.controller.start_server, busy_key="status_starting")
        self._schedule_status_poll()

    def _apply_window_icon(self) -> None:
        try:
            from PIL import ImageTk  # noqa: PLC0415

            img = build_tray_icon_image(size=64, status_state="stopped")
            self._window_icon_ref = ImageTk.PhotoImage(img)
            self.root.iconphoto(True, self._window_icon_ref)
        except Exception:
            pass

    def _build_shell(self) -> None:
        header = tk.Frame(self.root, bg=THEME["dark"], padx=20, pady=14)
        header.pack(fill="x")

        title_col = tk.Frame(header, bg=THEME["dark"])
        title_col.pack(side="left", fill="x", expand=True)

        tk.Label(
            title_col, text="Flowdow", bg=THEME["dark"], fg="#ffffff", font=("Segoe UI", 15, "bold")
        ).pack(anchor="w")
        self._hdr_sub = tk.Label(
            title_col, text="", bg=THEME["dark"], fg="#94a3b8", font=("Segoe UI", 9)
        )
        self._hdr_sub.pack(anchor="w")

        self._btn_lang = ttk.Button(
            header, text="", style="Secondary.TButton", command=self._toggle_language
        )
        self._btn_lang.pack(side="right")

        self._container = tk.Frame(self.root, bg=THEME["bg"], padx=22, pady=18)
        self._container.pack(fill="both", expand=True)

        self._wizard_view = ModeSelectionView(
            self._container,
            on_select_mode=self._handle_mode_selected,
            language=self.controller.prefs.language,
        )
        self._control_view = ControlPanelView(
            self._container,
            on_open_app=lambda: self._run_async(self.controller.open_app),
            on_toggle_server=self._handle_toggle_server,
            on_restart=lambda: self._run_async(
                self.controller.restart_server, busy_key="status_starting"
            ),
            on_copy_lan_link=self._handle_copy_lan_link,
            on_copy_token=self._handle_copy_token,
            on_create_backup=self._handle_create_backup,
            on_restore_backup=self._handle_restore_backup,
            on_open_data=lambda: self.controller.open_folder("data"),
            on_open_logs=lambda: self.controller.open_folder("logs"),
            on_switch_mode=self._handle_switch_mode,
            on_show_diagnostics=self._handle_show_diagnostics,
            on_toggle_native_window=lambda enabled: self.controller.set_open_mode(
                "webview" if enabled else "browser"
            ),
            on_toggle_minimize_tray=lambda enabled: self.controller.set_minimize_to_tray(enabled),
            on_open_advanced=self._handle_open_advanced,
            on_provision_service=lambda: self._run_async(
                self.controller.provision_lan_service,
                busy_key="status_starting",
                notify_on_success=True,
            ),
            language=self.controller.prefs.language,
        )

    def _dispatch_ui(self, fn: Callable[[], None]) -> None:
        if self._exiting:
            return
        try:
            self.root.after(0, fn)
        except tk.TclError:
            pass

    def _schedule_status_poll(self) -> None:
        if self._exiting:
            return
        try:
            self._poll_job = self.root.after(3000, self._poll_status)
        except tk.TclError:
            pass

    def _poll_status(self) -> None:
        if self._exiting:
            return
        if self._busy_label is None and self.controller.prefs.mode_selected:
            status = self.controller.refresh_status()
            self._apply_status_to_ui(status)
        self._schedule_status_poll()

    def _render_active_screen(self) -> None:
        lang = self.controller.prefs.language
        self.root.title(get_text(lang, "app_title"))
        self._hdr_sub.config(text=get_text(lang, "app_subtitle"))
        self._btn_lang.config(text=get_text(lang, "btn_lang_toggle"))

        if not self.controller.prefs.mode_selected:
            self._control_view.pack_forget()
            self._wizard_view.refresh_texts(lang)
            self._wizard_view.set_busy(self._busy_label is not None)
            self._wizard_view.pack(fill="both", expand=True)
        else:
            self._wizard_view.pack_forget()
            self._control_view.pack(fill="both", expand=True)
            self._apply_status_to_ui(self.controller.refresh_status())

    def _apply_status_to_ui(self, status: RuntimeStatus) -> None:
        lang = self.controller.prefs.language
        self._control_view.update_view(
            status=status,
            language=lang,
            open_mode=self.controller.prefs.open_mode,
            minimize_to_tray=self.controller.prefs.minimize_to_tray,
            team_url=self.controller.get_primary_team_url(status),
            setup_token=self.controller.read_setup_token(status),
            busy_label=self._busy_label,
            service_status=self.controller.get_service_status(),
        )
        self.tray.update_state(
            state="starting" if self._busy_label else status.state, language=lang
        )

    def _run_async(
        self,
        fn: Callable[[], ActionResult],
        *,
        busy_key: str | None = None,
        notify_on_success: bool = False,
    ) -> None:
        if self._busy_label is not None:
            return
        if busy_key is not None:
            self._busy_label = self.controller.t(busy_key)
            self._render_active_screen()

        def _worker() -> None:
            result = fn()
            self._dispatch_ui(lambda: self._on_async_done(result, notify_on_success))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_async_done(self, result: ActionResult, notify_on_success: bool) -> None:
        self._busy_label = None
        self._render_active_screen()
        if not result.ok:
            messagebox.showerror(self.controller.t("msg_error_title"), result.message)
        elif notify_on_success and result.message:
            messagebox.showinfo(self.controller.t("msg_info_title"), result.message)

    def _toggle_language(self) -> None:
        self.controller.set_language("en" if self.controller.prefs.language == "ru" else "ru")
        self._render_active_screen()

    def _handle_mode_selected(self, profile: LauncherProfile) -> None:
        self._run_async(
            lambda: self.controller.select_mode_and_start(profile, open_app=True),
            busy_key="status_starting",
        )

    def _handle_toggle_server(self) -> None:
        if self.controller.refresh_status().state == "running":
            self._run_async(self.controller.stop_server, busy_key="status_stopping")
        else:
            self._run_async(self.controller.start_server, busy_key="status_starting")

    def _handle_switch_mode(self) -> None:
        target: LauncherProfile = "lan" if self.controller.prefs.profile == "desktop" else "desktop"
        if not messagebox.askyesno(
            self.controller.t("confirm_switch_mode_title"),
            self.controller.t("confirm_switch_mode_body", self.controller.mode_label(target)),
        ):
            return
        self._run_async(lambda: self.controller.switch_mode(target), busy_key="status_starting")

    def _copy_to_clipboard(self, text: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update_idletasks()

    def _handle_copy_lan_link(self) -> None:
        url = self.controller.get_primary_team_url()
        if not url:
            messagebox.showwarning(
                self.controller.t("msg_info_title"), self.controller.t("err_no_lan_url")
            )
            return
        self._copy_to_clipboard(url)
        messagebox.showinfo(
            self.controller.t("msg_info_title"), self.controller.t("msg_link_copied", url)
        )

    def _handle_copy_token(self) -> None:
        token = self.controller.read_setup_token()
        if token:
            self._copy_to_clipboard(token)
            messagebox.showinfo(
                self.controller.t("msg_info_title"), self.controller.t("msg_token_copied")
            )

    def _handle_create_backup(self) -> None:
        self._run_async(self.controller.create_backup, notify_on_success=True)

    def _handle_restore_backup(self) -> None:
        chosen = filedialog.askopenfilename(
            parent=self.root,
            filetypes=[(self.controller.t("filedialog_zip_filter"), "*.zip")],
        )
        if not chosen:
            return
        if not messagebox.askyesno(
            self.controller.t("confirm_restore_title"),
            self.controller.t("confirm_restore_body", chosen),
        ):
            return
        self._run_async(
            lambda: self.controller.restore_backup(Path(chosen)),
            busy_key="status_starting",
            notify_on_success=True,
        )

    def _handle_show_diagnostics(self) -> None:
        report = self.controller.collect_diagnostics_report()
        win = tk.Toplevel(self.root)
        win.title(self.controller.t("diag_title"))
        win.geometry("680x480")
        win.configure(bg=THEME["bg"])

        txt = tk.Text(win, wrap="word", font=("Consolas", 9), bg="#ffffff", fg=THEME["text"])
        txt.insert("1.0", report)
        txt.config(state="disabled")
        txt.pack(fill="both", expand=True, padx=12, pady=(12, 8))

        def _copy_report() -> None:
            self._copy_to_clipboard(report)
            messagebox.showinfo(
                self.controller.t("msg_info_title"), self.controller.t("diag_copied"), parent=win
            )

        ttk.Button(
            win, text=self.controller.t("diag_copy"), style="Primary.TButton", command=_copy_report
        ).pack(pady=(0, 12))

    def _handle_open_advanced(self) -> None:
        AdvancedSettingsDialog(
            self.root,
            controller=self.controller,
            on_applied=self._render_active_screen,
        )

    def show_window(self) -> None:
        """Restores the main launcher window from tray and brings it to front."""
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.focus_force()
        except tk.TclError:
            pass

    def _on_window_close(self) -> None:
        if self.controller.prefs.minimize_to_tray and self.tray.is_available:
            self.root.withdraw()
            return
        self.exit_app()

    def exit_app(self) -> None:
        """Cleanly stops polling, removes tray icon, stops managed server, and exits."""
        if self._exiting:
            return
        self._exiting = True
        if self._poll_job is not None:
            try:
                self.root.after_cancel(self._poll_job)
            except tk.TclError:
                pass
        self.tray.stop()
        self.controller.shutdown_on_exit()
        try:
            self.root.quit()
            self.root.destroy()
        except tk.TclError:
            pass

    def run(self) -> int:
        """Runs the Tkinter main event loop."""
        self.root.mainloop()
        return 0


def launch_gui_app(
    *,
    project_root: Path | None = None,
    enable_tray: bool = True,
    auto_start: bool = True,
) -> int:
    """Initializes single-instance guard and launches the Flowdow GUI control center."""
    resolved_root = Path(project_root or Path(__file__).resolve().parents[2]).resolve()
    controller = LauncherController(project_root=resolved_root)
    lock_guard = SingleInstanceGuard(controller.prefs_store.prefs_path.with_name("launcher.lock"))
    if not lock_guard.acquire():
        try:
            temp_root = tk.Tk()
            temp_root.withdraw()
            messagebox.showinfo(
                controller.t("msg_info_title"), controller.t("already_running_notice")
            )
            temp_root.destroy()
        except Exception:
            pass
        return 0

    try:
        app = FlowdowLauncherApp(
            project_root=resolved_root,
            controller=controller,
            enable_tray=enable_tray,
            auto_start=auto_start,
        )
        return app.run()
    finally:
        lock_guard.release()
