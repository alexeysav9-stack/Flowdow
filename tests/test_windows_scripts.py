"""Verification tests for Windows launcher, PowerShell setup scripts, and admin bootstrapper."""

import ast
import base64
import json
import re
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model

from scripts import admin_bootstrap

BASE_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = BASE_DIR / "scripts"
PS_SCRIPT = SCRIPTS_DIR / "windows_setup.ps1"
MESSAGES_FILE = SCRIPTS_DIR / "windows_setup_messages.json"
ADMIN_BOOTSTRAP_PY = SCRIPTS_DIR / "admin_bootstrap.py"
START_BAT = BASE_DIR / "start_windows.bat"
STOP_BAT = BASE_DIR / "stop_windows.bat"


def test_windows_scripts_are_pure_ascii_with_crlf():
    """Ensures .bat and .ps1 files contain only 7-bit ASCII and CRLF endings for PS 5.1 safety."""
    for path in (START_BAT, STOP_BAT, PS_SCRIPT):
        raw = path.read_bytes()
        non_ascii = [(idx, b) for idx, b in enumerate(raw) if b >= 0x80]
        assert not non_ascii, (
            f"{path.name} contains non-ASCII bytes (e.g. {non_ascii[:5]}), "
            "which break Windows PowerShell 5.1 without BOM across locales."
        )
        without_crlf = raw.replace(b"\r\n", b"")
        assert b"\n" not in without_crlf, f"{path.name} contains bare LF line endings."


def test_windows_messages_catalog_complete_and_valid():
    """Verifies RU/EN message catalog parses as UTF-8 JSON and covers every Msg key."""
    catalog = json.loads(MESSAGES_FILE.read_text(encoding="utf-8"))
    assert "ru" in catalog and "en" in catalog
    assert isinstance(catalog["ru"], dict) and isinstance(catalog["en"], dict)

    ps_text = PS_SCRIPT.read_text(encoding="ascii")
    used_keys = set(re.findall(r'\bMsg\s+"([a-z0-9_]+)"', ps_text))
    assert used_keys, "Expected Msg calls in windows_setup.ps1"

    for lang in ("ru", "en"):
        missing = sorted(used_keys - set(catalog[lang].keys()))
        assert not missing, f"Missing '{lang}' translations in {MESSAGES_FILE.name}: {missing}"
        empty_vals = [k for k in used_keys if not str(catalog[lang][k]).strip()]
        assert not empty_vals, f"Empty '{lang}' translations: {empty_vals}"

    fallback_keys = set(re.findall(r"^\s{4}([a-z0-9_]+)\s*=", ps_text, flags=re.MULTILINE))
    missing_fallback = sorted(used_keys - fallback_keys)
    assert not missing_fallback, f"Missing fallback keys in windows_setup.ps1: {missing_fallback}"


def test_powershell_uses_bomless_utf8_and_valid_python_probe():
    """Verifies $OutputEncoding uses BOM-less UTF8 and embedded Python probe compiles."""
    ps_text = PS_SCRIPT.read_text(encoding="ascii")
    assert "$OutputEncoding = $Utf8NoBom" in ps_text
    assert "$OutputEncoding = [System.Text.Encoding]::UTF8" not in ps_text
    assert ADMIN_BOOTSTRAP_PY.is_file()

    probe_match = re.search(r'\$probeCode\s*=\s*"([^"]+)"', ps_text)
    assert probe_match is not None
    ast.parse(probe_match.group(1))


def test_windows_setup_supports_local_fallback_and_stop():
    """Verifies unsupported-Docker detection, Python fallback, and batch stop script wiring."""
    ps_text = PS_SCRIPT.read_text(encoding="ascii")
    assert "Test-DockerSupport" in ps_text
    assert "Ensure-Python312" in ps_text
    assert "Start-LocalFlowdowServer" in ps_text
    assert "django.db.backends.sqlite3" in ps_text
    assert "--noreload" in ps_text
    assert "admin_bootstrap.py" in ps_text

    start_bat = START_BAT.read_text(encoding="ascii")
    stop_bat = STOP_BAT.read_text(encoding="ascii")
    assert "windows_setup.ps1" in start_bat
    assert "start_windows.bat" in stop_bat and "-Stop" in stop_bat

    gitattributes = (BASE_DIR / ".gitattributes").read_text(encoding="utf-8")
    assert "*.bat text eol=crlf" in gitattributes
    assert "*.ps1 text eol=crlf" in gitattributes


@pytest.mark.django_db
def test_admin_bootstrap_check_and_create_handles_bom_and_validation(capsys, monkeypatch):
    """Tests admin_bootstrap check/create flows including BOM tolerance and error codes."""
    assert admin_bootstrap.main(["--check"]) == 0
    assert capsys.readouterr().out.strip() == "NO"

    # Weak password rejected with exit code 2
    weak_json = json.dumps(
        {"username": "winadmin", "email": "admin@flowdow.local", "password": "123"}
    )
    weak_b64 = base64.b64encode(weak_json.encode("utf-8")).decode("ascii")
    monkeypatch.setenv("FLOWDOW_ADMIN_PAYLOAD_B64", weak_b64)
    assert admin_bootstrap.main(["--create"]) == 2
    assert "VALIDATION_ERROR:" in capsys.readouterr().out

    # Valid payload with simulated PowerShell UTF-8 BOM + cp1251 mojibake prefix succeeds
    strong_json = json.dumps(
        {
            "username": "winadmin",
            "email": "admin@flowdow.local",
            "password": "Flowdow!Strong99Pass",
        }
    )
    strong_b64 = base64.b64encode(strong_json.encode("utf-8")).decode("ascii")
    monkeypatch.setenv("FLOWDOW_ADMIN_PAYLOAD_B64", "\ufeffп»ї" + strong_b64)
    assert admin_bootstrap.main(["--create"]) == 0
    assert "CREATED_OK" in capsys.readouterr().out

    user_model = get_user_model()
    created = user_model.objects.get(username="winadmin")
    assert created.is_superuser is True
    assert created.role == "ADMIN"

    # Check now reports YES
    assert admin_bootstrap.main(["--check"]) == 0
    assert capsys.readouterr().out.strip() == "YES"

    # Duplicate username reports USERNAME_EXISTS with exit code 3
    assert admin_bootstrap.main(["--create"]) == 3
    assert "USERNAME_EXISTS" in capsys.readouterr().out
