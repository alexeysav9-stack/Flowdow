"""Portable Flowdow desktop/LAN bundle builder using official Python 3.12 Embeddable."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from config.runtime.version import DEFAULT_APP_VERSION, read_pyproject_version
from packaging.assets import generate_flowdow_ico
from packaging.embed_python import (
    DEFAULT_PYTHON_EMBED_VERSION,
    download_embed_zip,
    graft_tkinter_and_dlls,
    prepare_embeddable_python,
)

EXCLUDED_DIR_NAMES: frozenset[str] = frozenset(
    {
        ".git",
        ".github",
        ".venv",
        "venv",
        "env",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".idea",
        ".vscode",
        "__pycache__",
        "build",
        "dist",
        "tests",
        "landing",
        "media",
        "staticfiles",
        "postgres_data",
        ".flowdow",
        "scripts",
        "docker",
        "packaging",
        "docs",
    }
)

EXCLUDED_FILE_NAMES: frozenset[str] = frozenset(
    {
        ".env",
        ".env.example",
        ".env.local",
        ".env.production.example",
        ".flowdow_setup_token",
        ".setup_token",
        ".secret_key",
        ".dockerignore",
        ".directory",
        ".DS_Store",
        ".flowdow-compose-v1.yml",
        "Dockerfile",
        "Dockerfile.prod",
        "docker-compose.yml",
        "docker-compose.prod.yml",
        "requirements.prod.txt",
        "Flowdow-GUI.bat",
        "start_windows.bat",
        "stop_windows.bat",
        "AGENTS.md",
        "ARCHITECTURE.md",
        "ARCHITECTURE.ru.md",
        "CONTRIBUTING.md",
        "CONTRIBUTING.ru.md",
        "DECISIONS.md",
        "DEPLOYMENT.md",
        "DEPLOYMENT.en.md",
        "INDEPENDENT_AUDIT_REPORT.md",
        "PRD.md",
        "README.ru.md",
        "ROADMAP.md",
        "ROADMAP.ru.md",
        "CHANGELOG.md",
        "CHANGELOG.ru.md",
    }
)

EXCLUDED_SUFFIXES: tuple[str, ...] = (".pyc", ".pyo", ".sqlite3", ".db", ".swp", ".swo")


@dataclass(slots=True)
class BundleConfig:
    """Parameters controlling creation of a self-contained portable Flowdow directory."""

    project_root: Path
    output_dir: Path
    version: str | None = None
    python_version: str = DEFAULT_PYTHON_EMBED_VERSION
    embed_zip: Path | None = None
    embed_sha256: str | None = None
    wheelhouse: Path | None = None
    tk_source_root: Path | None = None
    nssm_path: Path | None = None
    host_python: Path = field(default_factory=lambda: Path(sys.executable))
    install_deps: bool = True
    run_collectstatic: bool = True
    verify_imports: bool = True


@dataclass(frozen=True, slots=True)
class BundleResult:
    """Metadata produced after building a portable Flowdow distribution directory."""

    bundle_dir: Path
    app_dir: Path
    python_dir: Path
    icon_path: Path
    manifest_path: Path
    version: str
    python_version: str
    file_count: int


def read_project_version(project_root: Path) -> str:
    """Reads version from pyproject.toml."""
    return read_pyproject_version(Path(project_root)) or DEFAULT_APP_VERSION


def resolve_bundle_requirements(
    project_root: Path, *, target_platform: str | None = None
) -> list[str]:
    """Computes pip requirement specifiers from pyproject.toml for the Windows desktop bundle."""
    plat = target_platform or sys.platform
    data = tomllib.loads((Path(project_root) / "pyproject.toml").read_text(encoding="utf-8"))
    proj = data.get("project", {})
    base_deps = [str(d) for d in proj.get("dependencies", [])]
    desktop_deps = [str(d) for d in proj.get("optional-dependencies", {}).get("desktop", [])]

    selected: list[str] = []
    seen: set[str] = set()
    for spec in [*base_deps, *desktop_deps]:
        pkg_name = spec.split(";")[0].split(">")[0].split("<")[0].split("=")[0].strip().lower()
        if plat == "win32" and pkg_name == "gunicorn":
            continue
        if ";" in spec:
            spec_pkg, marker = spec.split(";", 1)
            if "sys_platform == 'win32'" in marker or 'sys_platform == "win32"' in marker:
                if plat != "win32":
                    continue
                spec = spec_pkg.strip()
        if spec not in seen:
            seen.add(spec)
            selected.append(spec)

    if plat == "win32" and not any(s.lower().startswith("tzdata") for s in selected):
        selected.append("tzdata>=2024.1")
    return selected


def is_excluded_rel_path(rel_path: Path) -> bool:
    """Returns True when a repository path must be omitted from the end-user bundle."""
    parts = rel_path.parts
    if not parts:
        return False
    if any(part in EXCLUDED_DIR_NAMES for part in parts):
        return True
    name = parts[-1]
    if name in EXCLUDED_FILE_NAMES or name.startswith(".env."):
        return True
    if name.endswith(EXCLUDED_SUFFIXES):
        return True
    return False


def stage_clean_app_tree(project_root: Path, app_dir: Path) -> int:
    """Copies production Flowdow Python code, templates, locale, and static sources cleanly."""
    src_root = Path(project_root).resolve()
    dst_root = Path(app_dir).resolve()
    dst_root.mkdir(parents=True, exist_ok=True)
    copied = 0

    for current_root, dirs, files in os.walk(src_root):
        current_path = Path(current_root)
        rel_dir = current_path.relative_to(src_root)
        dirs[:] = [
            d
            for d in dirs
            if not is_excluded_rel_path(rel_dir / d if rel_dir != Path(".") else Path(d))
        ]
        for fname in files:
            rel_file = (rel_dir / fname) if rel_dir != Path(".") else Path(fname)
            if is_excluded_rel_path(rel_file):
                continue
            target_file = dst_root / rel_file
            target_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(current_path / fname, target_file)
            copied += 1
    return copied


def strip_caches_and_bytecode(root_dir: Path) -> int:
    """Removes __pycache__ directories and stray .pyc/.pyo files inside the staged bundle."""
    removed = 0
    for item in list(Path(root_dir).rglob("*")):
        if not item.exists():
            continue
        if item.is_dir() and item.name == "__pycache__":
            shutil.rmtree(item, ignore_errors=True)
            removed += 1
        elif item.is_file() and item.suffix in (".pyc", ".pyo"):
            item.unlink(missing_ok=True)
            removed += 1
    return removed


def install_bundle_dependencies(
    *,
    host_python: Path,
    requirements: list[str],
    site_packages_dir: Path,
    wheelhouse: Path | None = None,
) -> None:
    """Installs Flowdow runtime + desktop dependencies into the embeddable site-packages folder."""
    cmd = [
        str(host_python),
        "-m",
        "pip",
        "install",
        "--prefer-binary",
        "--no-warn-script-location",
        "--upgrade",
        "--target",
        str(site_packages_dir),
    ]
    if wheelhouse is not None:
        cmd.extend(["--no-index", "--find-links", str(wheelhouse)])
    cmd.extend(requirements)

    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        detail = "\n".join(p for p in (res.stderr, res.stdout) if p).strip()
        raise RuntimeError(
            f"pip install into bundle failed (rc={res.returncode}):\n{detail[-1500:]}"
        )


def run_bundle_collectstatic(*, python_exe: Path, app_dir: Path) -> None:
    """Runs manage.py collectstatic --noinput into app_dir/staticfiles completely offline."""
    static_target = app_dir / "staticfiles"
    env = {
        k: v
        for k, v in os.environ.items()
        if k in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "LC_ALL")
    }
    env.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings",
            "FLOWDOW_RUNTIME_PROFILE": "prod",
            "DEBUG": "False",
            "SECRET_KEY": "flowdow-build-time-collectstatic-secret-key-min-50-chars-long",
            "ALLOWED_HOSTS": "localhost,127.0.0.1",
            "DB_ENGINE": "django.db.backends.sqlite3",
            "DB_NAME": ":memory:",
            "STATIC_ROOT": str(static_target),
            "PYTHONUTF8": "1",
        }
    )
    res = subprocess.run(
        [str(python_exe), "manage.py", "collectstatic", "--noinput", "--clear"],
        cwd=app_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0 or not static_target.is_dir() or not any(static_target.iterdir()):
        detail = "\n".join(p for p in (res.stderr, res.stdout) if p).strip()
        raise RuntimeError(
            f"collectstatic failed in bundle (rc={res.returncode}):\n{detail[-1200:]}"
        )


def verify_bundle_runtime_imports(*, python_exe: Path, app_dir: Path) -> None:
    """Verifies core runtime, GUI, Tcl/Tk, Win32 service, and tzdata imports inside the bundle."""
    probe = (
        "import django, waitress, whitenoise, docxtpl, openpyxl, lxml, psycopg, "
        "PIL, pystray, tkinter, _tkinter, sqlite3; "
        "from zoneinfo import ZoneInfo; ZoneInfo('Europe/Moscow'); "
        "import launcher.gui.app, config.settings"
    )
    if os.name == "nt":
        probe += "; import win32serviceutil, servicemanager"

    with tempfile.TemporaryDirectory(prefix="flowdow_bundle_probe_") as tmp_data:
        env = {
            k: v
            for k, v in os.environ.items()
            if k in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "LC_ALL")
        }
        env.update(
            {
                "DJANGO_SETTINGS_MODULE": "config.settings",
                "FLOWDOW_RUNTIME_PROFILE": "desktop",
                "FLOWDOW_DATA_DIR": tmp_data,
                "STATIC_ROOT": str(app_dir / "staticfiles"),
                "PYTHONUTF8": "1",
            }
        )
        res = subprocess.run(
            [str(python_exe), "-c", probe],
            cwd=app_dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
    if res.returncode != 0:
        detail = "\n".join(p for p in (res.stderr, res.stdout) if p).strip()
        raise RuntimeError(f"Bundled Python import verification failed:\n{detail[-1200:]}")


def build_portable_bundle(cfg: BundleConfig) -> BundleResult:
    """Constructs a clean, tested portable Flowdow bundle ready for ZIP or Inno Setup."""
    project_root = Path(cfg.project_root).resolve()
    version = cfg.version or read_project_version(project_root)
    output_dir = Path(cfg.output_dir).resolve()
    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    app_dir = output_dir / "app"
    python_dir = output_dir / "python"
    assets_dir = output_dir / "assets"

    embed_zip_path = (
        Path(cfg.embed_zip)
        if cfg.embed_zip is not None
        else download_embed_zip(
            cfg.python_version,
            output_dir.parent / f"python-{cfg.python_version}-embed-amd64.zip",
            expected_sha256=cfg.embed_sha256,
        )
    )
    prepare_embeddable_python(
        python_dir,
        embed_zip=embed_zip_path,
        py_version=cfg.python_version,
        tk_source_root=cfg.tk_source_root,
    )

    if cfg.install_deps:
        reqs = resolve_bundle_requirements(project_root)
        install_bundle_dependencies(
            host_python=cfg.host_python,
            requirements=reqs,
            site_packages_dir=python_dir / "Lib" / "site-packages",
            wheelhouse=cfg.wheelhouse,
        )
        if cfg.tk_source_root is not None or os.name == "nt":
            graft_tkinter_and_dlls(python_dir, tk_source_root=cfg.tk_source_root)

    copied_app_files = stage_clean_app_tree(project_root, app_dir)
    bundle_py = python_dir / ("python.exe" if os.name == "nt" else "python")
    static_runner = bundle_py if (cfg.install_deps and bundle_py.is_file()) else cfg.host_python

    if cfg.run_collectstatic:
        run_bundle_collectstatic(python_exe=static_runner, app_dir=app_dir)

    if cfg.nssm_path is not None and Path(cfg.nssm_path).is_file():
        tools_dir = app_dir / "tools"
        tools_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(cfg.nssm_path, tools_dir / "nssm.exe")

    strip_caches_and_bytecode(output_dir)
    icon_path = generate_flowdow_ico(assets_dir / "flowdow.ico")
    launcher_bat = output_dir / "Flowdow.bat"
    launcher_bat.write_text(
        '@echo off\r\ncd /d "%~dp0app"\r\nstart "" "%~dp0python\\pythonw.exe" -m launcher.gui\r\n',
        encoding="ascii",
    )

    manifest_path = output_dir / "bundle_manifest.json"
    manifest: dict[str, Any] = {
        "name": "Flowdow",
        "version": version,
        "python_version": cfg.python_version,
        "built_at_utc": datetime.now(UTC).isoformat(),
        "app_source_files": copied_app_files,
        "has_staticfiles": (app_dir / "staticfiles").is_dir(),
        "has_nssm": (app_dir / "tools" / "nssm.exe").is_file(),
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    if cfg.verify_imports and cfg.install_deps and bundle_py.is_file():
        verify_bundle_runtime_imports(python_exe=bundle_py, app_dir=app_dir)

    return BundleResult(
        bundle_dir=output_dir,
        app_dir=app_dir,
        python_dir=python_dir,
        icon_path=icon_path,
        manifest_path=manifest_path,
        version=version,
        python_version=cfg.python_version,
        file_count=copied_app_files,
    )
