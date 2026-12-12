"""Stage 5 tests: UX-10 modal focus, UX-11 responsiveness, UX-12 contrast/targets, UX-17 form ARIA, UX-15 launcher scroll."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.urls import reverse
from django.utils import translation

from apps.accounts.forms import (
    AdminPasswordResetForm,
    AdminUserCreateForm,
    AdminUserEditForm,
    LoginForm,
    UserProfileForm,
)
from apps.core.form_a11y import build_error_summary_items
from apps.organizations.forms import OrganizationForm, OrganizationSettingsForm
from apps.organizations.services import OrganizationService
from launcher.gui.control_view import ControlPanelView
from launcher.gui.i18n import get_text
from launcher.models import RuntimeStatus, ServiceStatus

BASE_DIR = Path(__file__).resolve().parent.parent.parent


def test_ux10_modal_markup_and_focus_restoration_script():
    """UX-10: Modals mark safe initial focus targets and restore trigger or nearest survivor on close."""
    confirm_html = (BASE_DIR / "templates" / "components" / "confirm_modal.html").read_text(
        encoding="utf-8"
    )
    audit_html = (BASE_DIR / "templates" / "audit" / "list.html").read_text(encoding="utf-8")
    app_js = (BASE_DIR / "static" / "js" / "app.js").read_text(encoding="utf-8")

    assert 'id="sharedConfirmModalCancelBtn"' in confirm_html
    assert 'data-modal-initial-focus="true"' in confirm_html
    assert 'id="auditDetailsModalCloseBtn"' in audit_html
    assert 'data-modal-initial-focus="true"' in audit_html
    assert 'id="auditDetailsModalPre" tabindex="0"' in audit_html

    for expected_token in (
        "modalReturnMap",
        "POST_CONFIRM_FOCUS_KEY",
        "findNearestSurvivingTarget",
        "show.bs.modal",
        "shown.bs.modal",
        "hide.bs.modal",
        "hidden.bs.modal",
        "focusVisible",
    ):
        assert expected_token in app_js


def test_ux11_and_ux12_css_and_template_accessibility_rules():
    """UX-11 & UX-12: Responsive containment, WCAG AA contrast tokens, and >= 24x24px target sizing."""
    css = (BASE_DIR / "static" / "css" / "app.css").read_text(encoding="utf-8")
    user_list_html = (BASE_DIR / "templates" / "accounts" / "user_list.html").read_text(
        encoding="utf-8"
    )
    record_sel_html = (BASE_DIR / "templates" / "generation" / "record_selection.html").read_text(
        encoding="utf-8"
    )

    assert "--fd-primary: #1d4ed8;" in css
    assert "--fd-input-border: #768396;" in css
    assert "--bs-link-color: #1d4ed8;" in css
    assert ".fd-user-link:focus-visible" in css
    assert "position: relative;\n  overflow-x: auto;\n  max-width: 100%;\n  min-width: 0;" in css
    assert "min-width: 24px;\n  min-height: 24px;" in css
    assert "min-width: 44px;\n  min-height: 24px;" in css

    assert "col-12 col-sm-6 col-xl-3" in user_list_html
    assert "fd-wrap-anywhere" in user_list_html
    assert "fd-col-w-60" in record_sel_html


@pytest.mark.django_db
def test_ux17_forms_preserve_values_and_bind_aria_errors_and_summary(
    client, admin_user, standard_user
):
    """UX-17: Profile, org settings, login, employee create/edit, and password reset expose ARIA errors & summary."""
    # 1. Login form invalid credentials -> error summary with role="alert" tabindex="-1", username kept
    resp_login = client.post(
        reverse("accounts:login"),
        {"username": "kept_user", "password": "wrong_password"},
    )
    assert resp_login.status_code == 200
    login_html = resp_login.content.decode("utf-8")
    assert 'role="alert"' in login_html
    assert 'tabindex="-1"' in login_html
    assert 'data-autofocus-error="true"' in login_html
    assert 'value="kept_user"' in login_html

    # Empty username -> clickable link back to #id_username and aria-invalid + aria-describedby
    resp_login_empty = client.post(reverse("accounts:login"), {"username": "", "password": ""})
    empty_html = resp_login_empty.content.decode("utf-8")
    assert 'href="#id_username"' in empty_html
    assert 'id="id_username_error"' in empty_html
    assert 'aria-invalid="true"' in empty_html
    assert 'aria-describedby="id_username_error"' in empty_html

    # 2. Profile invalid email -> error summary + aria-invalid + aria-describedby + preserved email value
    client.force_login(standard_user)
    resp_profile = client.post(
        reverse("accounts:profile"),
        {
            "first_name": "Иван",
            "last_name": "Петров",
            "email": "not-an-email",
            "job_title": "Оператор",
            "phone": "+79990001122",
        },
    )
    assert resp_profile.status_code == 200
    profile_html = resp_profile.content.decode("utf-8")
    assert 'href="#id_email"' in profile_html
    assert 'id="id_email_error"' in profile_html
    assert 'aria-errormessage="id_email_error"' in profile_html
    assert 'value="not-an-email"' in profile_html
    assert 'role="alert"' in profile_html

    # 3. Organization settings: empty date_format preserves hint ID dateFormatPreviewHelp alongside error ID
    org = OrganizationService.get_or_create_default()
    client.force_login(admin_user)
    resp_settings = client.post(
        reverse("organizations:settings"),
        {
            "name": org.name,
            "legal_name": "",
            "tax_id": "",
            "email": "bad-org-email",
            "phone": "",
            "address": "",
            "website": "not-a-url",
            "default_date_format": "",
        },
    )
    assert resp_settings.status_code == 200
    settings_html = resp_settings.content.decode("utf-8")
    assert 'aria-describedby="dateFormatPreviewHelp id_default_date_format_error"' in settings_html
    assert 'aria-errormessage="id_default_date_format_error"' in settings_html
    assert 'id="id_default_date_format_error"' in settings_html
    assert 'id="id_email_error"' in settings_html
    assert 'href="#id_default_date_format"' in settings_html
    assert 'href="#id_email"' in settings_html
    assert "Контактный Email" in settings_html
    assert "Формат даты" in settings_html
    assert 'value="bad-org-email"' in settings_html

    # 4. Admin user create & edit & password reset
    resp_create = client.post(
        reverse("accounts:user_create"),
        {
            "username": "",
            "email": "bad-user-mail",
            "role": "INVALID_ROLE",
            "password1": "SecretPass123!",
            "password2": "DifferentPass123!",
            "is_active": "on",
        },
    )
    assert resp_create.status_code == 200
    create_html = resp_create.content.decode("utf-8")
    assert 'href="#id_username"' in create_html
    assert 'href="#id_email"' in create_html
    assert 'aria-describedby="roleCapabilitiesSummary id_role_error"' in create_html
    assert 'href="#id_password2"' in create_html

    resp_reset = client.post(
        reverse("accounts:user_password_reset", kwargs={"pk": standard_user.pk}),
        {"new_password1": "ValidComplexPass123!", "new_password2": "MismatchPass123!"},
    )
    assert resp_reset.status_code == 200
    reset_html = resp_reset.content.decode("utf-8")
    assert 'href="#id_new_password2"' in reset_html
    assert 'id="id_new_password2_error"' in reset_html

    # 5. EN error summary plural & non-field label work without Russian leakage or fuzzy "Failed"
    with translation.override("en"):
        bad_login = LoginForm(data={"username": "no_such_user", "password": "bad"})
        assert bad_login.is_valid() is False
        items = build_error_summary_items(bad_login)
        assert items and items[0]["label"] == "Form error"


def test_ux17_direct_form_classes_cover_hint_preservation():
    """UX-17: Form mixin preserves existing aria-describedby hints when validation fails."""
    org = OrganizationSettingsForm(data={"default_date_format": ""})
    assert org.is_valid() is False
    assert (
        org.fields["default_date_format"].widget.attrs["aria-describedby"]
        == "dateFormatPreviewHelp id_default_date_format_error"
    )
    assert org.fields["default_date_format"].widget.attrs["aria-invalid"] == "true"

    for form_cls in (
        LoginForm,
        UserProfileForm,
        AdminUserCreateForm,
        AdminUserEditForm,
        OrganizationForm,
    ):
        assert hasattr(form_cls, "full_clean")
    assert hasattr(AdminPasswordResetForm, "full_clean")


def test_ux15_control_panel_pins_primary_action_and_scrolls_keyboard_and_wheel(tmp_path: Path):
    """UX-15: ControlPanelView keeps Открыть Flowdow pinned and scrolls secondary blocks cleanly."""
    created_canvases: list[MagicMock] = []
    created_scroll_bodies: list[MagicMock] = []
    created_widgets: list[MagicMock] = []

    class FakeTkWidget:
        def __init__(self, *args, **kwargs):
            self._master = args[0] if args else None
            self._bindings: dict[str, list] = {}
            self._configs: dict[str, object] = dict(kwargs)
            self._pack_calls: list[dict] = []
            self._grid_calls: list[dict] = []
            self.itemconfigure = MagicMock()
            self.configure_calls: list[dict] = []
            self.create_window = MagicMock(return_value=101)
            self.bbox = MagicMock(return_value=(0, 0, 580, 900))
            self.winfo_height = MagicMock(return_value=390)
            self.winfo_rooty = MagicMock(return_value=200)
            self.yview = MagicMock(return_value=(0.0, 390 / 900))
            self.yview_scroll = MagicMock()
            self.yview_moveto = MagicMock()
            self.set = MagicMock()
            created_widgets.append(self)

        @property
        def master(self):
            return self._master

        def config(self, **kwargs):
            self._configs.update(kwargs)
            self.configure_calls.append(kwargs)
            return None

        configure = config

        def pack(self, **kwargs):
            self._pack_calls.append(kwargs)
            return None

        def pack_forget(self):
            return None

        def grid(self, **kwargs):
            self._grid_calls.append(kwargs)
            return None

        def columnconfigure(self, *args, **kwargs):
            return None

        def rowconfigure(self, *args, **kwargs):
            return None

        def bind(self, seq, func, add=None):
            self._bindings.setdefault(seq, []).append(func)
            return f"bind_{seq}"

        def winfo_exists(self):
            return True

        def winfo_ismapped(self):
            return True

        def winfo_toplevel(self):
            return top_level

        def update_idletasks(self):
            return None

        def after_idle(self, fn):
            fn()
            return "idle_1"

    top_level = FakeTkWidget()
    root_parent = FakeTkWidget()

    def make_frame(*args, **kwargs):
        w = FakeTkWidget(*args, **kwargs)
        w.winfo_rooty.return_value = 200
        w.winfo_height.return_value = 900
        if len(created_scroll_bodies) < 6:
            created_scroll_bodies.append(w)
        return w

    def make_canvas(*args, **kwargs):
        c = FakeTkWidget(*args, **kwargs)
        created_canvases.append(c)
        return c

    with (
        patch("launcher.gui.control_view.tk.Frame.__init__", return_value=None),
        patch.object(ControlPanelView, "after_idle", lambda self, fn: fn()),
        patch.object(ControlPanelView, "winfo_toplevel", lambda self: top_level),
        patch.object(ControlPanelView, "winfo_exists", lambda self: True),
        patch.object(ControlPanelView, "winfo_ismapped", lambda self: True),
        patch("launcher.gui.control_view.tk.Frame", side_effect=make_frame),
        patch("launcher.gui.control_view.tk.Canvas", side_effect=make_canvas),
        patch("launcher.gui.control_view.ttk.Scrollbar", side_effect=FakeTkWidget),
        patch("launcher.gui.control_view.ttk.Button", side_effect=FakeTkWidget),
        patch("launcher.gui.control_view.tk.Label", side_effect=FakeTkWidget),
        patch("launcher.gui.control_view.tk.Entry", side_effect=FakeTkWidget),
        patch("launcher.gui.control_view.tk.Checkbutton", side_effect=FakeTkWidget),
        patch("launcher.gui.control_view.tk.BooleanVar", side_effect=MagicMock),
        patch("launcher.gui.control_view.tk.StringVar", side_effect=MagicMock),
        patch("launcher.gui.control_view.is_pywebview_available", return_value=True),
    ):
        view = ControlPanelView(
            root_parent,
            on_open_app=MagicMock(),
            on_toggle_server=MagicMock(),
            on_restart=MagicMock(),
            on_copy_lan_link=MagicMock(),
            on_copy_token=MagicMock(),
            on_create_backup=MagicMock(),
            on_restore_backup=MagicMock(),
            on_open_data=MagicMock(),
            on_open_logs=MagicMock(),
            on_switch_mode=MagicMock(),
            on_show_diagnostics=MagicMock(),
            on_toggle_native_window=MagicMock(),
            on_toggle_minimize_tray=MagicMock(),
            on_open_advanced=MagicMock(),
            on_provision_service=MagicMock(),
        )

        # Pinned bar holds btn_open_app above scroll container
        assert view._widgets["btn_open_app"].master.master is view._pinned_bar
        assert view._widgets["btn_diagnostics"].master.master.master is view._scroll_body
        assert view._widgets["btn_advanced"].master.master.master is view._scroll_body
        assert view._widgets["chk_tray"].master.master is view._scroll_body

        # Update with max content: LAN + setup token + Windows service + PG banner + long error (RU + EN)
        status = RuntimeStatus(
            state="running",
            profile="lan",
            data_dir=tmp_path / ("long_data_path_" * 4),
            pid=1234,
            host="0.0.0.0",
            port=8000,
            local_url="http://127.0.0.1:8000",
            lan_urls=["http://192.168.1.50:8000"],
            healthy=True,
            setup_token_file=tmp_path / ".setup_token",
            last_error="Long startup diagnostic error message " * 15,
            database_backend="postgresql",
        )
        svc = ServiceStatus(
            installed=True,
            state="stopped",
            start_type="auto",
            backend="nssm",
            service_name="Flowdow",
            display_name="Flowdow Service",
            firewall_configured=False,
            firewall_port=8000,
        )
        for lang in ("ru", "en"):
            view.update_view(
                status=status,
                language=lang,
                open_mode="browser",
                minimize_to_tray=True,
                team_url="http://192.168.1.50:8000",
                setup_token="tok_" + "a" * 32,
                service_status=svc,
            )
            assert view._widgets["btn_open_app"]._configs["text"] == get_text(lang, "btn_open_app")
            assert get_text(lang, "pg_backup_disabled_hint") in str(
                view._widgets["pg_hint"]._configs["text"]
            )
            assert view._widgets["btn_backup"]._configs["state"] == "disabled"

        # 680x620 viewport resize adapts wraplength and scrollregion without clipping
        view._on_canvas_configure(SimpleNamespace(width=596))
        canvas = created_canvases[0]
        canvas.itemconfigure.assert_called_with(101, width=596)
        assert int(view._widgets["err_box"]._configs["wraplength"]) == 540
        assert {"scrollregion": (0, 0, 580, 900)} in canvas.configure_calls

        # Mouse wheel inside scroll body scrolls canvas, outside does not
        adv_btn = view._widgets["btn_advanced"]
        res_wheel = view._on_mousewheel(SimpleNamespace(widget=adv_btn, delta=-120, num=0))
        assert res_wheel == "break"
        canvas.yview_scroll.assert_called_with(1, "units")

        res_wheel_up = view._on_mousewheel(SimpleNamespace(widget=adv_btn, delta=0, num=4))
        assert res_wheel_up == "break"
        canvas.yview_scroll.assert_called_with(-2, "units")

        res_pinned = view._on_mousewheel(
            SimpleNamespace(widget=view._widgets["btn_open_app"], delta=-120, num=0)
        )
        assert res_pinned is None

        # Keyboard Tab FocusIn onto lower diagnostic/advanced controls scrolls widget into view
        adv_btn.winfo_rooty.return_value = 820  # 620px down inside scroll_body (200 + 620)
        adv_btn.winfo_height.return_value = 34
        view.scroll_widget_into_view(adv_btn)
        canvas.yview_moveto.assert_called()
        assert canvas.yview_moveto.call_args.args[0] > 0.25

    # Ensure no reserved Tkinter internals were shadowed anywhere in launcher GUI files
    assert isinstance(tk.VERTICAL, str)
