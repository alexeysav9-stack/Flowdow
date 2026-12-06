"""Tests for Stage 3 GUI launcher: i18n, prefs store, single-instance lock, tray, WebView, CLI, and controller lifecycle."""

from __future__ import annotations

import ast
import json
import re
import socket
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PIL import Image

from launcher import __main__ as launcher_top_main
from launcher.gui import __main__ as gui_cli
from launcher.gui import os_actions, webview_host
from launcher.gui.app import FlowdowLauncherApp, launch_gui_app
from launcher.gui.controller import LauncherController
from launcher.gui.i18n import MESSAGES, get_text
from launcher.gui.settings_store import LauncherPreferences, LauncherPrefsStore, resolve_prefs_file
from launcher.gui.single_instance import SingleInstanceGuard
from launcher.gui.tray import TrayController, build_tray_icon_image
from launcher.network import DEFAULT_PORT, is_port_available

BASE_DIR = Path(__file__).resolve().parent.parent


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def test_i18n_ru_en_parity_and_placeholders():
    """RU and EN catalogs stay 100% synchronized in keys and format placeholders."""
    assert set(MESSAGES["ru"]) == set(MESSAGES["en"])
    placeholder_re = re.compile(r"\{\d+\}")
    for key in MESSAGES["ru"]:
        ru_val = MESSAGES["ru"][key]
        en_val = MESSAGES["en"][key]
        assert isinstance(ru_val, str) and ru_val.strip()
        assert isinstance(en_val, str) and en_val.strip()
        assert placeholder_re.findall(ru_val) == placeholder_re.findall(en_val), key

    assert get_text("ru", "tray_tooltip", "Запущен") == "Flowdow (Запущен)"
    assert get_text("en", "tray_tooltip", "Running") == "Flowdow (Running)"
    assert get_text("unknown_lang", "btn_open_app") == MESSAGES["ru"]["btn_open_app"]


def test_prefs_store_roundtrip_and_sanitization(tmp_path: Path, monkeypatch):
    """LauncherPrefsStore loads safe defaults, persists choices, and sanitizes corrupt values."""
    prefs_file = tmp_path / "cfg" / "launcher_prefs.json"
    monkeypatch.setenv("FLOWDOW_LAUNCHER_PREFS", str(prefs_file))
    assert resolve_prefs_file() == prefs_file

    store = LauncherPrefsStore(prefs_file)
    defaults = store.load()
    assert defaults == LauncherPreferences()

    custom = LauncherPreferences(
        mode_selected=True,
        profile="lan",
        language="en",
        preferred_port=9123,
        open_mode="webview",
        minimize_to_tray=False,
        custom_data_dir=str(tmp_path / "data"),
    )
    saved_path = store.save(custom)
    assert saved_path == prefs_file
    assert store.load() == custom

    # Invalid JSON falls back safely to defaults
    prefs_file.write_text("{corrupt", encoding="utf-8")
    assert store.load() == LauncherPreferences()

    # Invalid field values get sanitized individually
    prefs_file.write_text(
        json.dumps(
            {
                "mode_selected": True,
                "profile": "invalid_profile",
                "language": "fr",
                "preferred_port": 99999,
                "open_mode": "electron",
                "minimize_to_tray": False,
                "custom_data_dir": "   ",
            }
        ),
        encoding="utf-8",
    )
    sanitized = store.load()
    assert sanitized.mode_selected is True
    assert sanitized.profile == "desktop"
    assert sanitized.language == "ru"
    assert sanitized.preferred_port == DEFAULT_PORT
    assert sanitized.open_mode == "browser"
    assert sanitized.minimize_to_tray is False
    assert sanitized.custom_data_dir is None


def test_single_instance_guard_acquire_conflict_and_stale_recovery(tmp_path: Path):
    """SingleInstanceGuard blocks concurrent instances, recovers stale locks, and releases cleanly."""
    lock_file = tmp_path / "launcher.lock"
    first = SingleInstanceGuard(lock_file)
    second = SingleInstanceGuard(lock_file)

    assert first.acquire() is True
    assert lock_file.is_file()
    assert second.acquire() is False

    first.release()
    assert not lock_file.exists()

    # Stale lock file pointing to an unused port recovers cleanly
    closed_port = _pick_free_port()
    lock_file.write_text(str(closed_port), encoding="utf-8")
    assert second.acquire() is True
    assert second.lock_file.read_text(encoding="utf-8").isdigit()
    second.release()


def test_tray_icon_image_and_controller_behavior():
    """Programmatic RGBA icon renders all states and TrayController degrades cleanly or updates live."""
    for state in ("running", "stopped", "starting", "stopping", "error"):
        img = build_tray_icon_image(size=64, status_state=state)
        assert isinstance(img, Image.Image)
        assert img.mode == "RGBA"
        assert img.size == (64, 64)

    callbacks = {
        "on_open_window": MagicMock(),
        "on_open_app": MagicMock(),
        "on_start_server": MagicMock(),
        "on_stop_server": MagicMock(),
        "on_backup": MagicMock(),
        "on_exit": MagicMock(),
    }

    # Build a fake headless pystray module so TrayController menu & updates are tested without X11
    created_icons: list[MagicMock] = []

    class FakeMenuItem:
        def __init__(self, text, action, default=False, enabled=True):
            self.text = text
            self.action = action
            self.default = default
            self.enabled = enabled

    class FakeMenu:
        SEPARATOR = "---"

        def __init__(self, *items):
            self.items = items

    class FakeIcon:
        def __init__(self, name, icon, title, menu):
            self.name = name
            self.icon = icon
            self.title = title
            self.menu = menu
            self.run_detached = MagicMock()
            self.update_menu = MagicMock()
            self.stop = MagicMock()
            created_icons.append(self)

    fake_pystray = SimpleNamespace(Icon=FakeIcon, Menu=FakeMenu, MenuItem=FakeMenuItem)

    tray = TrayController(**callbacks, language="ru")
    with patch.dict(sys.modules, {"pystray": fake_pystray}):
        assert tray.start() is True
        assert tray.is_available is True
        assert len(created_icons) == 1
        fake_icon = created_icons[0]
        fake_icon.run_detached.assert_called_once()
        assert MESSAGES["ru"]["status_stopped"] in fake_icon.title

        # When stopped: open_app item is disabled, start action calls on_start_server
        menu_items = [i for i in fake_icon.menu.items if isinstance(i, FakeMenuItem)]
        assert menu_items[1].enabled is False
        menu_items[2].action(fake_icon, menu_items[2])
        callbacks["on_start_server"].assert_called_once()

        # Update to running + EN
        tray.update_state(state="running", language="en")
        fake_icon.update_menu.assert_called_once()
        assert MESSAGES["en"]["status_running"] in fake_icon.title
        en_items = [i for i in fake_icon.menu.items if isinstance(i, FakeMenuItem)]
        assert en_items[1].enabled is True
        assert en_items[2].text == MESSAGES["en"]["tray_stop_server"]
        en_items[0].action(fake_icon, en_items[0])
        en_items[1].action(fake_icon, en_items[1])
        en_items[2].action(fake_icon, en_items[2])
        en_items[3].action(fake_icon, en_items[3])
        en_items[4].action(fake_icon, en_items[4])
        callbacks["on_open_window"].assert_called_once()
        callbacks["on_open_app"].assert_called_once()
        callbacks["on_stop_server"].assert_called_once()
        callbacks["on_backup"].assert_called_once()
        callbacks["on_exit"].assert_called_once()

        tray.stop()
        fake_icon.stop.assert_called_once()
        assert tray.is_available is False

    # Graceful failure if run_detached raises on broken desktop session
    failing_pystray = SimpleNamespace(
        Icon=MagicMock(side_effect=RuntimeError("no X display")),
        Menu=FakeMenu,
        MenuItem=FakeMenuItem,
    )
    failing_tray = TrayController(**callbacks, language="en")
    with patch.dict(sys.modules, {"pystray": failing_pystray}):
        assert failing_tray.start() is False
        assert failing_tray.is_available is False


def test_webview_host_and_os_explorer_helpers(tmp_path: Path):
    """open_flowdow_url picks child WebView when available or falls back cleanly to browser."""
    with patch("launcher.gui.webview_host.webbrowser.open") as mock_browser:
        res = webview_host.open_flowdow_url("http://127.0.0.1:8000/", prefer_native=False)
        assert res == "browser"
        mock_browser.assert_called_once_with("http://127.0.0.1:8000/")

    with (
        patch("launcher.gui.webview_host.is_pywebview_available", return_value=False),
        patch("launcher.gui.webview_host.webbrowser.open") as mock_browser,
    ):
        res = webview_host.open_flowdow_url("http://127.0.0.1:8000/", prefer_native=True)
        assert res == "browser"
        mock_browser.assert_called_once()

    with (
        patch("launcher.gui.webview_host.is_pywebview_available", return_value=True),
        patch("launcher.gui.webview_host.subprocess.Popen") as mock_popen,
        patch("launcher.gui.webview_host.webbrowser.open") as mock_browser,
    ):
        res = webview_host.open_flowdow_url(
            "http://127.0.0.1:8000/",
            prefer_native=True,
            project_root=BASE_DIR,
        )
        assert res == "webview"
        mock_popen.assert_called_once()
        cmd = mock_popen.call_args.args[0]
        assert "-m" in cmd and "launcher.gui.webview_host" in cmd
        mock_browser.assert_not_called()

    # Fallback when Popen raises OSError
    with (
        patch("launcher.gui.webview_host.is_pywebview_available", return_value=True),
        patch("launcher.gui.webview_host.subprocess.Popen", side_effect=OSError("spawn error")),
        patch("launcher.gui.webview_host.webbrowser.open") as mock_browser,
    ):
        res = webview_host.open_flowdow_url("http://127.0.0.1:8000/", prefer_native=True)
        assert res == "browser"
        mock_browser.assert_called_once()

    # OS explorer helper creates folder and delegates cleanly
    target = tmp_path / "open_me"
    with (
        patch("launcher.gui.os_actions.subprocess.Popen") as mock_popen,
        patch("launcher.gui.os_actions.os.startfile", MagicMock(), create=True) as mock_startfile,
    ):
        os_actions.open_path_in_os_explorer(target)
        assert target.is_dir()
        if sys.platform == "win32":
            mock_startfile.assert_called_once_with(str(target))
        else:
            mock_popen.assert_called_once()


def test_controller_full_lifecycle_desktop_lan_backup_diagnostics(tmp_path: Path):
    """End-to-end controller workflow: desktop start, WebView toggle, LAN switch + token, backup/restore, exit."""
    port = _pick_free_port()
    data_dir = tmp_path / "flowdow_data"
    static_dir = tmp_path / "staticfiles"
    prefs_file = tmp_path / "prefs.json"

    store = LauncherPrefsStore(prefs_file)
    store.save(
        LauncherPreferences(
            mode_selected=False,
            profile="desktop",
            language="ru",
            preferred_port=port,
            open_mode="browser",
            minimize_to_tray=True,
            custom_data_dir=str(data_dir),
        )
    )

    opened_urls: list[tuple[str, bool]] = []
    opened_folders: list[Path] = []
    observed_states: list[str] = []

    controller = LauncherController(
        project_root=BASE_DIR,
        prefs_store=store,
        static_root=static_dir,
        url_opener=lambda url, native: (
            opened_urls.append((url, native)) or ("webview" if native else "browser")
        ),
        folder_opener=lambda p: opened_folders.append(p),
        on_status_changed=lambda st: observed_states.append(st.state),
    )

    try:
        initial = controller.refresh_status()
        assert initial.state == "stopped"
        assert controller.prefs.mode_selected is False

        # First-run desktop selection starts server and opens browser URL
        start_res = controller.select_mode_and_start("desktop", open_app=True)
        assert start_res.ok is True
        assert start_res.status is not None
        assert start_res.status.state == "running"
        assert start_res.status.healthy is True
        assert controller.prefs.mode_selected is True
        assert opened_urls[-1] == (f"http://127.0.0.1:{start_res.status.port}", False)
        assert controller.read_setup_token(start_res.status) is None

        # Switching open_mode preference updates open_app native flag
        controller.set_open_mode("webview")
        open_res = controller.open_app()
        assert open_res.ok is True
        assert open_res.data == "webview"
        assert opened_urls[-1][1] is True

        # Switch to LAN mode -> restarts on 0.0.0.0 and generates .setup_token
        lan_res = controller.switch_mode("lan")
        assert lan_res.ok is True
        assert lan_res.status is not None
        assert lan_res.status.state == "running"
        assert lan_res.status.profile == "lan"
        assert lan_res.status.host == "0.0.0.0"

        token = controller.read_setup_token(lan_res.status)
        assert token is not None and len(token) >= 16

        team_url = controller.get_primary_team_url(lan_res.status)
        assert team_url is not None and team_url.startswith("http://")

        # Create backup while running, then restore cleanly
        bkp_res = controller.create_backup()
        assert bkp_res.ok is True
        assert bkp_res.data.archive_path.is_file()

        restore_res = controller.restore_backup(bkp_res.data.archive_path)
        assert restore_res.ok is True
        assert restore_res.status is not None
        assert restore_res.status.state == "running"

        # Diagnostics JSON report & OS folders
        diag_json = controller.collect_diagnostics_report()
        diag = json.loads(diag_json)
        assert diag["db_exists"] is True
        assert diag["health"]["healthy"] is True

        assert controller.open_folder("data").ok is True
        assert controller.open_folder("logs").ok is True
        assert opened_folders == [data_dir, data_dir / "logs"]

        assert "running" in observed_states
    finally:
        final_status = controller.shutdown_on_exit()
        assert final_status.state == "stopped"
        assert is_port_available("127.0.0.1", port) is True


def test_cli_entrypoints_and_app_close_behavior_mocked_tk(tmp_path: Path, monkeypatch):
    """CLI parses flags cleanly and FlowdowLauncherApp honors minimize-to-tray vs explicit exit."""
    prefs_file = tmp_path / "prefs.json"
    monkeypatch.setenv("FLOWDOW_LAUNCHER_PREFS", str(prefs_file))

    with patch("launcher.gui.__main__.launch_gui_app", return_value=0) as mock_launch:
        rc = gui_cli.main(["--no-tray", "--no-autostart"])
        assert rc == 0
        mock_launch.assert_called_once_with(enable_tray=False, auto_start=False)

    assert launcher_top_main is not None

    # Duplicate-instance lock check aborts cleanly without opening main GUI loop
    with (
        patch("launcher.gui.app.SingleInstanceGuard.acquire", return_value=False),
        patch("launcher.gui.app.tk.Tk", side_effect=RuntimeError("no X display")),
    ):
        assert launch_gui_app(project_root=BASE_DIR, enable_tray=False, auto_start=False) == 0

    # Mock Tk/ttk widgets to verify close-to-tray vs exit shutdown in headless CI
    fake_root = MagicMock()
    fake_root.after.return_value = "poll_1"

    store = LauncherPrefsStore(prefs_file)
    store.save(LauncherPreferences(custom_data_dir=str(tmp_path / "data"), minimize_to_tray=True))
    controller = LauncherController(
        project_root=BASE_DIR,
        prefs_store=store,
        static_root=tmp_path / "static",
    )
    controller.shutdown_on_exit = MagicMock(return_value=controller.refresh_status())  # type: ignore[method-assign]

    fake_tray = MagicMock()
    fake_tray.is_available = True

    with (
        patch("launcher.gui.app.tk.Tk", return_value=fake_root),
        patch("launcher.gui.app.configure_ttk_styles"),
        patch("launcher.gui.app.tk.Frame", return_value=MagicMock()),
        patch("launcher.gui.app.tk.Label", return_value=MagicMock()),
        patch("launcher.gui.app.ttk.Button", return_value=MagicMock()),
        patch("launcher.gui.app.ModeSelectionView", return_value=MagicMock()),
        patch("launcher.gui.app.ControlPanelView", return_value=MagicMock()),
        patch("launcher.gui.app.TrayController", return_value=fake_tray),
    ):
        app = FlowdowLauncherApp(
            project_root=BASE_DIR,
            controller=controller,
            enable_tray=True,
            auto_start=False,
        )
        # Close with tray available + minimize_to_tray=True -> withdraws window instead of shutting down
        app._on_window_close()
        fake_root.withdraw.assert_called_once()
        controller.shutdown_on_exit.assert_not_called()

        # Disabling minimize_to_tray makes window close exit app & stop server cleanly
        controller.set_minimize_to_tray(False)
        app._on_window_close()
        fake_tray.stop.assert_called_once()
        controller.shutdown_on_exit.assert_called_once()
        fake_root.quit.assert_called_once()
        fake_root.destroy.assert_called_once()


def test_tk_subclasses_never_shadow_tkinter_internals_and_crash_log(tmp_path: Path, monkeypatch):
    """Prevents Tk widget attribute collisions (e.g. self._w) and verifies pythonw crash logging."""
    forbidden_attrs = {"_w", "tk", "master", "children", "widgetName"}
    for view_name in ("control_view.py", "wizard_view.py", "advanced_dialog.py"):
        tree = ast.parse((BASE_DIR / "launcher" / "gui" / view_name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if (
                        isinstance(target, ast.Attribute)
                        and isinstance(target.value, ast.Name)
                        and target.value.id == "self"
                    ):
                        assert target.attr not in forbidden_attrs, (
                            f"{view_name} assigns reserved Tkinter attribute self.{target.attr}"
                        )

    prefs_file = tmp_path / "prefs.json"
    monkeypatch.setenv("FLOWDOW_LAUNCHER_PREFS", str(prefs_file))
    with (
        patch("launcher.gui.__main__.launch_gui_app", side_effect=RuntimeError("boom startup")),
        patch("launcher.gui.__main__._show_native_error_dialog") as mock_dlg,
    ):
        rc = gui_cli.main([])
        assert rc == 1
        if sys.platform == "win32":
            mock_dlg.assert_called_once()
            assert "boom startup" in mock_dlg.call_args.args[0]
    crash_log = prefs_file.with_name("launcher_crash.log")
    assert crash_log.is_file()
    assert "RuntimeError: boom startup" in crash_log.read_text(encoding="utf-8")
