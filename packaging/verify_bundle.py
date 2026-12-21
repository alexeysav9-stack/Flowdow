"""Live bundle verification runner (Django check/migrate, Waitress HTTP, and Tkinter init)."""

from __future__ import annotations

import argparse
import http.client
import json
import os
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _http_get(port: int, path: str, timeout: float = 5.0) -> tuple[int, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", path, headers={"Host": f"127.0.0.1:{port}"})
        resp = conn.getresponse()
        return int(resp.status), resp.read()
    finally:
        conn.close()


def verify_portable_bundle(
    bundle_dir: Path,
    *,
    check_tk: bool = False,
    startup_timeout: float = 35.0,
    python_override: Path | None = None,
) -> dict[str, Any]:
    """Verifies bundled assets, Tkinter init via pythonw.exe, migrate, and live Waitress HTTP."""
    bundle = Path(bundle_dir).resolve()
    app_dir = bundle / "app"
    py_dir = bundle / "python"
    py_exe = py_dir / ("python.exe" if os.name == "nt" else "python")
    pyw_exe = py_dir / ("pythonw.exe" if os.name == "nt" else "python")
    if not pyw_exe.is_file():
        pyw_exe = py_exe

    required_files = (
        py_exe,
        pyw_exe,
        bundle / "assets" / "flowdow.ico",
        bundle / "Flowdow.bat",
        app_dir / "manage.py",
        app_dir / "staticfiles" / "css" / "app.css",
    )
    for req_file in required_files:
        if not req_file.is_file():
            raise FileNotFoundError(f"Expected bundled runtime file missing: {req_file}")

    run_py = Path(python_override) if python_override is not None else py_exe
    run_pyw = Path(python_override) if python_override is not None else pyw_exe

    with tempfile.TemporaryDirectory(prefix="flowdow_bundle_smoke_") as tmp_data:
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

        tk_checked = False
        if check_tk:
            tk_res = subprocess.run(
                [
                    str(run_pyw),
                    "-c",
                    "import tkinter as tk; r = tk.Tk(); r.withdraw(); r.update_idletasks(); r.destroy()",
                ],
                cwd=app_dir,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            if tk_res.returncode != 0:
                detail = "\n".join(p for p in (tk_res.stderr, tk_res.stdout) if p).strip()
                raise RuntimeError(f"Bundled pythonw.exe Tkinter check failed:\n{detail[-1200:]}")
            tk_checked = True

        chk = subprocess.run(
            [str(run_py), "manage.py", "check"],
            cwd=app_dir,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        if chk.returncode != 0:
            detail = "\n".join(p for p in (chk.stderr, chk.stdout) if p).strip()
            raise RuntimeError(f"Bundled manage.py check failed:\n{detail[-1200:]}")

        mig = subprocess.run(
            [str(run_py), "manage.py", "migrate", "--noinput"],
            cwd=app_dir,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        if mig.returncode != 0:
            detail = "\n".join(p for p in (mig.stderr, mig.stdout) if p).strip()
            raise RuntimeError(f"Bundled manage.py migrate failed:\n{detail[-1200:]}")

        port = _pick_free_port()
        srv_env = {**env, "FLOWDOW_PORT": str(port)}
        srv = subprocess.Popen(
            [
                str(run_pyw),
                "manage.py",
                "run_waitress",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--threads",
                "2",
                "--skip-migrate",
            ],
            cwd=app_dir,
            env=srv_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + float(startup_timeout)
            healthy = False
            while time.monotonic() < deadline:
                if srv.poll() is not None:
                    out_bytes = srv.stdout.read() if srv.stdout else b""
                    raise RuntimeError(
                        f"Bundled Waitress exited early (rc={srv.returncode}):\n"
                        f"{out_bytes.decode('utf-8', 'replace')[-1500:]}"
                    )
                try:
                    status, body = _http_get(port, "/health/", timeout=1.5)
                    if status == 200 and b'"healthy"' in body:
                        healthy = True
                        break
                except OSError:
                    pass
                time.sleep(0.25)

            if not healthy:
                raise RuntimeError(
                    f"Bundled Waitress server failed health check within {startup_timeout}s."
                )

            setup_code, setup_body = _http_get(port, "/setup/", timeout=5.0)
            if setup_code != 200 or b"csrfmiddlewaretoken" not in setup_body:
                raise RuntimeError(f"Unexpected bundled /setup/ HTTP {setup_code}")

            manifest_file = bundle / "bundle_manifest.json"
            if manifest_file.is_file():
                expected_ver = str(
                    json.loads(manifest_file.read_text(encoding="utf-8")).get("version") or ""
                ).strip()
                if expected_ver and f"v{expected_ver}".encode() not in setup_body:
                    raise RuntimeError(
                        f"Bundled /setup/ page does not display expected version v{expected_ver}"
                    )

            # Check the assembled UI, including fonts and illustrations absent from HTML links.
            for folder in ("css", "js", "img", "vendor/onest", "vendor/bootstrap-icons/fonts"):
                assets = (app_dir / "static" / folder).glob("*")
                for asset in assets:
                    if asset.suffix not in {".css", ".js", ".svg", ".webp", ".woff2"}:
                        continue
                    path = f"/static/{folder}/{asset.name}"
                    code, body = _http_get(port, path, timeout=5.0)
                    if code != 200 or body != asset.read_bytes():
                        raise RuntimeError(
                            f"Missing or mismatched bundled asset: {path} (HTTP {code})"
                        )
        finally:
            if srv.poll() is None:
                srv.terminate()
                try:
                    srv.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    srv.kill()
                    srv.wait(timeout=5)
            if srv.stdout is not None:
                srv.stdout.close()

    return {
        "bundle_dir": str(bundle),
        "tk_checked": tk_checked,
        "migrate_ok": True,
        "http_health_ok": True,
        "http_setup_ok": True,
        "http_static_ok": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify built portable Flowdow Windows bundle")
    parser.add_argument("--bundle-dir", required=True, help="Path to built bundle directory")
    parser.add_argument(
        "--check-tk", action="store_true", help="Initialize hidden Tk window using pythonw.exe"
    )
    args = parser.parse_args(argv)

    report = verify_portable_bundle(Path(args.bundle_dir), check_tk=bool(args.check_tk))
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
