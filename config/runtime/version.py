"""Application version resolution shared across Django runtime, packaging, and backups."""

from __future__ import annotations

import json
import tomllib
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as dist_version
from pathlib import Path

DEFAULT_APP_VERSION = "0.5.0"


def read_bundle_manifest_version(project_root: Path) -> str | None:
    """Reads the built release version from bundle_manifest.json in or above project_root."""
    root = Path(project_root).resolve()
    for candidate in (root.parent / "bundle_manifest.json", root / "bundle_manifest.json"):
        if not candidate.is_file():
            continue
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            continue
        if isinstance(data, dict):
            raw = str(data.get("version") or "").strip()
            if raw:
                return raw
    return None


def read_pyproject_version(project_root: Path) -> str | None:
    """Reads [project].version from pyproject.toml under project_root."""
    pyproject = Path(project_root) / "pyproject.toml"
    if not pyproject.is_file():
        return None
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    raw = str(data.get("project", {}).get("version") or "").strip()
    return raw or None


def resolve_app_version(project_root: Path | None = None) -> str:
    """Resolves the effective Flowdow version from bundle manifest, pyproject, or package metadata."""
    root = Path(project_root) if project_root is not None else Path(__file__).resolve().parents[2]
    manifest_ver = read_bundle_manifest_version(root)
    if manifest_ver:
        return manifest_ver
    pyproject_ver = read_pyproject_version(root)
    if pyproject_ver:
        return pyproject_ver
    try:
        installed = dist_version("flowdow").strip()
        if installed:
            return installed
    except PackageNotFoundError:
        pass
    return DEFAULT_APP_VERSION
