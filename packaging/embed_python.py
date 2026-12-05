"""Official Python 3.12 Embeddable Package fetcher, ._pth writer, and Tcl/Tk + pywin32 grafter."""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

DEFAULT_PYTHON_EMBED_VERSION = "3.12.8"


def embed_download_url(py_version: str) -> str:
    """Returns the official python.org HTTPS URL for the 64-bit Windows embeddable archive."""
    cleaned = py_version.strip()
    return f"https://www.python.org/ftp/python/{cleaned}/python-{cleaned}-embed-amd64.zip"


def verify_sha256(file_path: Path, expected_sha256: str) -> str:
    """Computes SHA-256 of file_path and raises ValueError on mismatch."""
    digest = hashlib.sha256()
    with open(file_path, "rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    actual = digest.hexdigest().lower()
    expected = expected_sha256.strip().lower()
    if actual != expected:
        raise ValueError(
            f"SHA-256 mismatch for {file_path.name}: expected {expected}, got {actual}."
        )
    return actual


def download_embed_zip(
    py_version: str,
    dest_zip: Path,
    *,
    expected_sha256: str | None = None,
    timeout: float = 120.0,
) -> Path:
    """Downloads python-{version}-embed-amd64.zip atomically over HTTPS."""
    dest = Path(dest_zip)
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = embed_download_url(py_version)
    if not url.startswith("https://"):
        raise ValueError(f"Refusing insecure embed download URL: {url}")

    tmp_path = dest.with_name(f"{dest.name}.part.{os.getpid()}")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "FlowdowPackager/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp, open(tmp_path, "wb") as out:
            shutil.copyfileobj(resp, out, length=1024 * 256)
        if expected_sha256:
            verify_sha256(tmp_path, expected_sha256)
        os.replace(tmp_path, dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return dest


def extract_zip_safely(zip_path: Path, target_dir: Path) -> None:
    """Extracts zip_path into target_dir while blocking Zip-Slip path traversal or symlinks."""
    dest_root = Path(target_dir).resolve()
    dest_root.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(zip_path, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise ValueError(f"Corrupt entry inside {zip_path.name}: {bad}")
        for info in zf.infolist():
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise ValueError(f"Unsupported symlink entry in {zip_path.name}: {info.filename}")
            rel = Path(info.filename)
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"Unsafe archive entry path in {zip_path.name}: {info.filename}")
            resolved = (dest_root / rel).resolve()
            if resolved != dest_root and dest_root not in resolved.parents:
                raise ValueError(f"Archive path escapes target directory: {info.filename}")
            if info.is_dir():
                resolved.mkdir(parents=True, exist_ok=True)
            else:
                resolved.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, open(resolved, "wb") as dst:
                    shutil.copyfileobj(src, dst)


def build_python_pth_content(major_minor: str = "312") -> str:
    """Builds python312._pth enabling site, bundled ../app source, site-packages, and pywin32."""
    lines = [
        f"python{major_minor}.zip",
        ".",
        r"..\app",
        "Lib",
        r"Lib\site-packages",
        r"Lib\site-packages\win32",
        r"Lib\site-packages\win32\lib",
        r"Lib\site-packages\Pythonwin",
        r"Lib\site-packages\pywin32_system32",
        "import site",
    ]
    return "\n".join(lines) + "\n"


def generate_sitecustomize_content() -> str:
    """Generates sitecustomize.py configuring bundled Tcl/Tk paths and pywin32 DLL search dirs."""
    return '''"""Runtime path initializer for Flowdow's portable Python Embeddable bundle."""

import os
import sys
from pathlib import Path


def _configure_portable_runtime() -> None:
    py_root = Path(sys.executable).resolve().parent
    tcl_base = py_root / "tcl"
    if tcl_base.is_dir():
        for env_key, prefix in (("TCL_LIBRARY", "tcl8"), ("TK_LIBRARY", "tk8")):
            if env_key not in os.environ:
                matches = sorted(p for p in tcl_base.iterdir() if p.is_dir() and p.name.startswith(prefix))
                if matches:
                    os.environ[env_key] = str(matches[0])

    if os.name == "nt" and hasattr(os, "add_dll_directory"):
        for candidate in (
            py_root,
            py_root / "DLLs",
            py_root / "Lib" / "site-packages" / "pywin32_system32",
        ):
            if candidate.is_dir():
                try:
                    os.add_dll_directory(str(candidate))
                except OSError:
                    pass


_configure_portable_runtime()
'''


def graft_tkinter_and_dlls(python_dir: Path, tk_source_root: Path | None = None) -> list[str]:
    """Copies Tcl/Tk runtime files (omitted in upstream embed zip) and pywin32 DLLs into bundle."""
    copied: list[str] = []
    source_root = Path(tk_source_root) if tk_source_root is not None else Path(sys.base_prefix)

    tk_pkg_src = source_root / "Lib" / "tkinter"
    if tk_pkg_src.is_dir():
        shutil.copytree(tk_pkg_src, python_dir / "Lib" / "tkinter", dirs_exist_ok=True)
        copied.append("Lib/tkinter")

    dlls_src = source_root / "DLLs"
    if dlls_src.is_dir():
        for pattern in ("_tkinter*.pyd", "tcl*.dll", "tk*.dll", "zlib1.dll"):
            for item in dlls_src.glob(pattern):
                if item.is_file():
                    shutil.copy2(item, python_dir / item.name)
                    copied.append(item.name)

    tcl_src = source_root / "tcl"
    if tcl_src.is_dir():
        shutil.copytree(tcl_src, python_dir / "tcl", dirs_exist_ok=True)
        copied.append("tcl")

    # pywin32 pythonservice.exe looks beside executable / python312.dll for pywintypes & pythoncom
    pywin32_sys = python_dir / "Lib" / "site-packages" / "pywin32_system32"
    if pywin32_sys.is_dir():
        for dll_item in pywin32_sys.glob("*.dll"):
            if dll_item.is_file():
                shutil.copy2(dll_item, python_dir / dll_item.name)
                copied.append(dll_item.name)

    pyservice_exe = python_dir / "Lib" / "site-packages" / "win32" / "pythonservice.exe"
    if pyservice_exe.is_file():
        shutil.copy2(pyservice_exe, python_dir / "pythonservice.exe")
        copied.append("pythonservice.exe")

    return copied


def prepare_embeddable_python(
    python_dir: Path,
    *,
    embed_zip: Path,
    py_version: str = DEFAULT_PYTHON_EMBED_VERSION,
    tk_source_root: Path | None = None,
) -> Path:
    """Extracts Python Embeddable archive and applies ._pth, sitecustomize.py, and Tcl/Tk runtime."""
    extract_zip_safely(embed_zip, python_dir)
    major_minor = "".join(py_version.split(".")[:2]) or "312"

    for stale_pth in python_dir.glob("*._pth"):
        if stale_pth.name != f"python{major_minor}._pth":
            stale_pth.unlink(missing_ok=True)

    (python_dir / f"python{major_minor}._pth").write_text(
        build_python_pth_content(major_minor), encoding="utf-8"
    )
    (python_dir / "sitecustomize.py").write_text(generate_sitecustomize_content(), encoding="utf-8")
    (python_dir / "Lib" / "site-packages").mkdir(parents=True, exist_ok=True)

    if tk_source_root is not None or os.name == "nt":
        graft_tkinter_and_dlls(python_dir, tk_source_root=tk_source_root)
    return python_dir
