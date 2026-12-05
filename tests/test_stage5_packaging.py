"""Tests for Stage 5: portable Python 3.12 Embeddable bundle, Inno Setup script, upgrade hooks, and CI workflow."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import stat
import sys
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from launcher import packaging_hooks
from launcher.gui.single_instance import WINDOWS_APP_MUTEX, SingleInstanceGuard
from launcher.models import RuntimeStatus, ServiceStatus
from packaging import build_bundle, verify_bundle
from packaging.assets import generate_flowdow_ico
from packaging.bundle import read_project_version, resolve_bundle_requirements
from packaging.embed_python import (
    build_python_pth_content,
    embed_download_url,
    extract_zip_safely,
    generate_sitecustomize_content,
    graft_tkinter_and_dlls,
    verify_sha256,
)

BASE_DIR = Path(__file__).resolve().parent.parent


def test_embed_python_url_sha256_pth_sitecustomize_and_zip_slip(tmp_path: Path):
    """Validates official embeddable URL, SHA-256 verification, ._pth, sitecustomize AST, and Zip-Slip checks."""
    assert embed_download_url("3.12.8") == (
        "https://www.python.org/ftp/python/3.12.8/python-3.12.8-embed-amd64.zip"
    )

    sample = tmp_path / "payload.bin"
    sample.write_bytes(b"flowdow-embed-bytes")
    digest = hashlib.sha256(b"flowdow-embed-bytes").hexdigest()
    assert verify_sha256(sample, digest) == digest
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        verify_sha256(sample, "0" * 64)

    pth = build_python_pth_content("312")
    assert "python312.zip" in pth
    assert r"..\app" in pth
    assert r"Lib\site-packages" in pth
    assert "import site" in pth

    site_code = generate_sitecustomize_content()
    ast.parse(site_code)
    assert "TCL_LIBRARY" in site_code and "TK_LIBRARY" in site_code
    assert "add_dll_directory" in site_code

    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../escape.txt", "pwned")
    with pytest.raises(ValueError, match="Unsafe archive entry path"):
        extract_zip_safely(evil_zip, tmp_path / "out")

    symlink_zip = tmp_path / "sym.zip"
    with zipfile.ZipFile(symlink_zip, "w") as zf:
        info = zipfile.ZipInfo("link.txt")
        info.external_attr = 0o120777 << 16
        zf.writestr(info, "/etc/passwd")
    with pytest.raises(ValueError, match="Unsupported symlink entry"):
        extract_zip_safely(symlink_zip, tmp_path / "out_sym")


def test_resolve_bundle_requirements_and_ico_generation(tmp_path: Path):
    """Windows bundle excludes gunicorn, includes desktop/service/tzdata deps, and builds a valid multi-size ICO."""
    win_reqs = resolve_bundle_requirements(BASE_DIR, target_platform="win32")
    joined = "\n".join(win_reqs).lower()
    for required in (
        "django",
        "waitress",
        "whitenoise",
        "docxtpl",
        "openpyxl",
        "djangorestframework",
        "python-dotenv",
        "psycopg",
        "pillow",
        "pystray",
        "pywebview",
        "pywin32",
        "tzdata",
    ):
        assert required in joined
    assert not any(r.lower().startswith("gunicorn") for r in win_reqs)

    ico_path = generate_flowdow_ico(tmp_path / "assets" / "flowdow.ico")
    assert ico_path.is_file()
    with Image.open(ico_path) as ico_img:
        assert ico_img.format == "ICO"
        assert ico_img.size[0] >= 128


def test_build_portable_bundle_end_to_end_collectstatic_and_exclusions(tmp_path: Path):
    """End-to-end bundle build copies app, grafts Tcl/Tk, runs collectstatic cleanly, and strips tests/secrets."""
    assert not (BASE_DIR / "staticfiles").exists()

    # Build a local test python-embed zip and matching CPython tk source root
    embed_zip = tmp_path / "python-3.12.8-embed-amd64.zip"
    with zipfile.ZipFile(embed_zip, "w") as zf:
        zf.writestr("python312.dll", b"dll")
        zf.writestr("python.exe", b"exe")
        zf.writestr("pythonw.exe", b"exew")
        zf.writestr("python312.zip", b"zip")
        zf.writestr("python312._pth", "python312.zip\n#import site\n")

    tk_root = tmp_path / "cpython_tk"
    (tk_root / "Lib" / "tkinter").mkdir(parents=True)
    (tk_root / "Lib" / "tkinter" / "__init__.py").write_text("# tk", encoding="utf-8")
    (tk_root / "DLLs").mkdir(parents=True)
    (tk_root / "DLLs" / "_tkinter.pyd").write_bytes(b"pyd")
    (tk_root / "DLLs" / "tcl86t.dll").write_bytes(b"tcldll")
    (tk_root / "DLLs" / "tk86t.dll").write_bytes(b"tkdll")
    (tk_root / "tcl" / "tcl8.6").mkdir(parents=True)
    (tk_root / "tcl" / "tcl8.6" / "init.tcl").write_text("# init", encoding="utf-8")
    (tk_root / "tcl" / "tk8.6").mkdir(parents=True)
    (tk_root / "tcl" / "tk8.6" / "tk.tcl").write_text("# tk", encoding="utf-8")

    bundle_out = tmp_path / "bundle_out"
    rc = build_bundle.main(
        [
            "--project-root",
            str(BASE_DIR),
            "--output-dir",
            str(bundle_out),
            "--embed-zip",
            str(embed_zip),
            "--tk-source-root",
            str(tk_root),
            "--skip-pip",
            "--skip-verify",
        ]
    )
    assert rc == 0

    app_dir = bundle_out / "app"
    py_dir = bundle_out / "python"

    # Collectstatic ran inside the bundle WITHOUT polluting repo root staticfiles/
    assert (app_dir / "staticfiles" / "css" / "app.css").is_file()
    assert (
        app_dir / "staticfiles" / "vendor" / "bootstrap" / "css" / "bootstrap.min.css"
    ).is_file()
    assert not (BASE_DIR / "staticfiles").exists()

    # Source tree exclusions strictly enforced
    for omitted in (
        "tests",
        ".git",
        ".github",
        ".venv",
        ".env",
        "flowdow.sqlite3",
        "scripts",
        "docker",
        "packaging",
        "start_windows.bat",
        "Dockerfile.prod",
    ):
        assert not (app_dir / omitted).exists(), f"Excluded path leaked into bundle: {omitted}"
    assert not list(bundle_out.rglob("__pycache__"))

    # Embedded Python + Tcl/Tk + sitecustomize + ._pth properly prepared
    assert (py_dir / "python312._pth").is_file()
    assert r"..\app" in (py_dir / "python312._pth").read_text(encoding="utf-8")
    assert (py_dir / "sitecustomize.py").is_file()
    assert (py_dir / "_tkinter.pyd").is_file()
    assert (py_dir / "tcl86t.dll").is_file()
    assert (py_dir / "tcl" / "tcl8.6" / "init.tcl").is_file()
    assert (py_dir / "Lib" / "tkinter" / "__init__.py").is_file()

    # pywin32 DLLs and pythonservice.exe placed next to python.exe when present in site-packages
    pywin32_sys = py_dir / "Lib" / "site-packages" / "pywin32_system32"
    pywin32_sys.mkdir(parents=True)
    (pywin32_sys / "pywintypes312.dll").write_bytes(b"pywin")
    win32_dir = py_dir / "Lib" / "site-packages" / "win32"
    win32_dir.mkdir(parents=True)
    (win32_dir / "pythonservice.exe").write_bytes(b"svc-exe")
    copied_dlls = graft_tkinter_and_dlls(py_dir, tk_source_root=tk_root)
    assert "pywintypes312.dll" in copied_dlls
    assert "pythonservice.exe" in copied_dlls
    assert (py_dir / "pywintypes312.dll").is_file()
    assert (py_dir / "pythonservice.exe").is_file()

    # Portable Flowdow.bat launcher created cleanly in bundle root
    bat_bytes = (bundle_out / "Flowdow.bat").read_bytes()
    assert all(b < 0x80 for b in bat_bytes)
    assert "pythonw.exe" in bat_bytes.decode("ascii")
    assert "-m launcher.gui" in bat_bytes.decode("ascii")

    # Live bundle smoke verification (manage check, migrate, Waitress HTTP + static CSS)
    py_shim = py_dir / ("python.exe" if os.name == "nt" else "python")
    py_shim.write_text(f'#!/bin/sh\nexec {sys.executable!r} "$@"\n', encoding="utf-8")
    py_shim.chmod(py_shim.stat().st_mode | stat.S_IXUSR)
    smoke_report = verify_bundle.verify_portable_bundle(bundle_out, check_tk=False)
    assert smoke_report["migrate_ok"] is True
    assert smoke_report["http_health_ok"] is True
    assert smoke_report["http_setup_ok"] is True
    assert smoke_report["http_static_ok"] is True

    manifest = json.loads((bundle_out / "bundle_manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == read_project_version(BASE_DIR)
    assert manifest["has_staticfiles"] is True
    assert (bundle_out / "assets" / "flowdow.ico").is_file()


def test_packaging_hooks_and_windows_mutex(tmp_path: Path):
    """Installer lifecycle hooks stop running instances before update and restart auto-start services after."""
    fake_svc = MagicMock()
    fake_svc.get_status.return_value = ServiceStatus(
        True, "running", "auto", "nssm", "FlowdowServer", "Flowdow", True, 8000
    )
    fake_mgr = MagicMock()
    fake_mgr.get_status.return_value = RuntimeStatus(
        "running", "desktop", tmp_path, 999, "127.0.0.1", 8000, None, [], True, None
    )

    with (
        patch("launcher.packaging_hooks.WindowsServiceManager", return_value=fake_svc),
        patch("launcher.packaging_hooks.FlowdowRuntimeManager", return_value=fake_mgr),
        patch("launcher.packaging_hooks.is_user_admin", return_value=True),
    ):
        assert packaging_hooks.main(["stop-before-update", "--project-root", str(BASE_DIR)]) == 0
        fake_svc.stop.assert_called_once()
        fake_mgr.stop.assert_called_once()

        fake_svc.get_status.return_value = ServiceStatus(
            True, "stopped", "auto", "nssm", "FlowdowServer", "Flowdow", True, 8000
        )
        assert packaging_hooks.main(["post-update", "--project-root", str(BASE_DIR)]) == 0
        fake_svc.start.assert_called_once()

    # Verify Windows mutex acquisition hook cleanly runs when os.name == 'nt'
    fake_kernel32 = MagicMock()
    fake_kernel32.CreateMutexW.return_value = 4242
    guard = SingleInstanceGuard(tmp_path / "inst.lock")
    with (
        patch("launcher.gui.single_instance.os.name", "nt"),
        patch(
            "launcher.gui.single_instance.ctypes.windll",
            MagicMock(kernel32=fake_kernel32),
            create=True,
        ),
    ):
        guard._acquire_windows_mutex()
        fake_kernel32.CreateMutexW.assert_called_once_with(None, False, WINDOWS_APP_MUTEX)
        guard._release_windows_mutex()
        fake_kernel32.CloseHandle.assert_called_once_with(4242)


def test_inno_setup_and_github_release_workflow_contracts():
    """Validates Inno Setup script settings (lowest privileges, data preservation) and GitHub Actions workflow."""
    iss_path = BASE_DIR / "packaging" / "installer" / "flowdow.iss"
    iss_text = iss_path.read_text(encoding="utf-8")

    assert "AppId={{B4A8D9E2-6C7F-4D5A-9B3E-1F2A8C4D9E01}" in iss_text
    assert "PrivilegesRequired=lowest" in iss_text
    assert f'#define MyAppMutex "{WINDOWS_APP_MUTEX}"' in iss_text
    assert "AppMutex={#MyAppMutex}" in iss_text
    assert "OutputBaseFilename=Flowdow-Setup" in iss_text
    assert "https://github.com/alexeysav9-stack/Flowdow" in iss_text
    assert "github.com/flowdow/flowdow" not in iss_text
    assert "CloseApplications=yes" in iss_text
    assert "Russian.isl" in iss_text and "Default.isl" in iss_text
    assert r"{autoprograms}\{#MyAppName}" in iss_text
    assert r"{autodesktop}\{#MyAppName}" in iss_text
    assert r'{app}\python\pythonw.exe"; Parameters: "-m launcher.gui"' in iss_text
    assert "launcher.packaging_hooks stop-before-update" in iss_text
    assert "launcher.packaging_hooks post-update" in iss_text
    # Ensure uninstaller/upgrade directives NEVER wipe %LOCALAPPDATA%\Flowdow or %PROGRAMDATA%\Flowdow
    uninstall_section = iss_text.split("[UninstallDelete]", 1)[1].split("[Code]", 1)[0]
    uninstall_directives = "\n".join(
        line
        for line in uninstall_section.splitlines()
        if line.strip() and not line.strip().startswith(";")
    ).upper()
    assert uninstall_directives
    for forbidden_dir in ("LOCALAPPDATA", "PROGRAMDATA", "COMMONAPPDATA", "FLOWDOW_DATA_DIR"):
        assert forbidden_dir not in uninstall_directives

    wf_path = BASE_DIR / ".github" / "workflows" / "release-windows.yml"
    wf_text = wf_path.read_text(encoding="utf-8")
    assert "runs-on: windows-latest" in wf_text
    assert 'tags:\n      - "v*"' in wf_text
    assert "workflow_dispatch:" in wf_text
    assert "contents: write" in wf_text
    assert "python -m packaging.build_bundle" in wf_text
    assert "python -m packaging.verify_bundle" in wf_text
    assert "test_stage6_acceptance.py" in wf_text
    assert "--tk-source-root" in wf_text
    assert r"packaging\installer\flowdow.iss" in wf_text
    assert "Flowdow-Setup.exe" in wf_text
    assert "/VERYSILENT" in wf_text
    assert "Flowdow.lnk" in wf_text
    assert "SHA256SUMS.txt" in wf_text
    assert "softprops/action-gh-release" in wf_text

    # Validate pyproject.toml build-system & explicit package discovery for pip install -e
    import tomllib

    pyproject = tomllib.loads((BASE_DIR / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["build-system"]["build-backend"] == "setuptools.build_meta"
    includes = pyproject["tool"]["setuptools"]["packages"]["find"]["include"]
    for pkg_glob in ("apps*", "config*", "launcher*", "packaging*"):
        assert pkg_glob in includes

    dockerfile_text = (BASE_DIR / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY pyproject.toml README.md /app/" in dockerfile_text
