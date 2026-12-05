"""Verification tests for Windows launcher, PowerShell setup modules, and admin bootstrapper."""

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
PS_MODULES_DIR = SCRIPTS_DIR / "windows"
MESSAGES_FILE = SCRIPTS_DIR / "windows_setup_messages.json"
ADMIN_BOOTSTRAP_PY = SCRIPTS_DIR / "admin_bootstrap.py"
START_BAT = BASE_DIR / "start_windows.bat"
STOP_BAT = BASE_DIR / "stop_windows.bat"


def _all_ps_files() -> list[Path]:
    return [PS_SCRIPT, *sorted(PS_MODULES_DIR.glob("*.ps1"))]


def _assert_ps_syntax_balance(path: Path) -> None:
    text = path.read_text(encoding="ascii")
    idx, length = 0, len(text)
    braces, parens, line = 0, 0, 1
    in_str: str | bool = False
    while idx < length:
        ch = text[idx]
        if ch == "\n":
            line += 1
        if not in_str:
            if ch == '"':
                in_str = '"'
            elif ch == "'":
                in_str = "'"
            elif ch == "#":
                while idx < length and text[idx] != "\n":
                    idx += 1
                continue
            elif ch == "{":
                braces += 1
            elif ch == "}":
                braces -= 1
                assert braces >= 0, f"Unmatched '}}' in {path.name}:{line}"
            elif ch == "(":
                parens += 1
            elif ch == ")":
                parens -= 1
                assert parens >= 0, f"Unmatched ')' in {path.name}:{line}"
        else:
            if in_str == '"':
                if ch == "`" and idx + 1 < length:
                    idx += 1
                elif ch == '"':
                    in_str = False
            elif in_str == "'":
                if ch == "'" and idx + 1 < length and text[idx + 1] == "'":
                    idx += 1
                elif ch == "'":
                    in_str = False
        idx += 1
    assert not in_str, f"Unclosed string literal ({in_str}) in {path.name}"
    assert braces == 0, f"Unbalanced braces ({braces}) in {path.name}"
    assert parens == 0, f"Unbalanced parens ({parens}) in {path.name}"


def test_windows_scripts_are_pure_ascii_with_consistent_endings_and_syntax():
    """Ensures all .bat and .ps1 files use 7-bit ASCII, consistent EOL, and balanced syntax."""
    ps_files = _all_ps_files()
    assert len(ps_files) == 5

    for path in (START_BAT, STOP_BAT, *ps_files):
        raw = path.read_bytes()
        non_ascii = [(idx, b) for idx, b in enumerate(raw) if b >= 0x80]
        assert not non_ascii, (
            f"{path.name} contains non-ASCII bytes (e.g. {non_ascii[:5]}), "
            "which break Windows PowerShell 5.1 without BOM across locales."
        )
        # Disallow mixed CRLF/LF endings (pure CRLF or clean Linux-editor LF normalized by .gitattributes)
        if b"\r\n" in raw:
            without_crlf = raw.replace(b"\r\n", b"")
            assert b"\n" not in without_crlf, f"{path.name} mixes CRLF and bare LF line endings."

    for ps_path in ps_files:
        _assert_ps_syntax_balance(ps_path)


def test_windows_messages_catalog_complete_and_valid():
    """Verifies RU/EN message catalog parses as UTF-8 JSON and covers every Msg key."""
    catalog = json.loads(MESSAGES_FILE.read_text(encoding="utf-8"))
    assert "ru" in catalog and "en" in catalog
    assert isinstance(catalog["ru"], dict) and isinstance(catalog["en"], dict)

    used_keys: set[str] = set()
    for ps_path in _all_ps_files():
        used_keys.update(re.findall(r'\bMsg\s+"([a-z0-9_]+)"', ps_path.read_text(encoding="ascii")))
    assert used_keys, "Expected Msg calls across Windows PowerShell scripts"

    for lang in ("ru", "en"):
        missing = sorted(used_keys - set(catalog[lang].keys()))
        assert not missing, f"Missing '{lang}' translations in {MESSAGES_FILE.name}: {missing}"
        empty_vals = [k for k in used_keys if not str(catalog[lang][k]).strip()]
        assert not empty_vals, f"Empty '{lang}' translations: {empty_vals}"

    messages_ps = (PS_MODULES_DIR / "messages.ps1").read_text(encoding="ascii")
    fallback_keys = set(re.findall(r"^\s{4}([a-z0-9_]+)\s*=", messages_ps, flags=re.MULTILINE))
    missing_fallback = sorted(used_keys - fallback_keys)
    assert not missing_fallback, f"Missing fallback keys in messages.ps1: {missing_fallback}"


def test_windows_setup_handles_outdated_docker_and_standard_users():
    """Verifies outdated-Docker detection, Compose v1 compatibility and admin-free Local Mode."""
    docker_text = (PS_MODULES_DIR / "docker.ps1").read_text(encoding="ascii")
    common_text = (PS_MODULES_DIR / "common.ps1").read_text(encoding="ascii")
    setup_text = PS_SCRIPT.read_text(encoding="ascii")
    local_text = (PS_MODULES_DIR / "local_python.ps1").read_text(encoding="ascii")
    start_bat = START_BAT.read_text(encoding="ascii")

    # Docker version/health diagnostics and legacy Compose fallback
    assert "MinDockerDesktopVersion" in docker_text
    assert "Get-DockerReadiness" in docker_text
    assert "Test-DockerAccessDenied" in docker_text
    assert "Find-DockerComposeExe" in docker_text
    assert "Get-ComposeInvocation" in docker_text
    assert "New-ComposeV1CompatFile" in docker_text
    assert "Invoke-ComposeQuiet" in docker_text
    assert "warn_docker_outdated" in docker_text

    # Admin detection and no-elevation Local Mode
    assert "function Test-IsAdmin" in common_text
    assert "info_no_admin" in setup_text
    assert "info_local_mode_no_admin" in setup_text
    assert "AllowUpgrade:$isAdmin" in setup_text
    assert "warn_local_server_retry" in local_text

    # Batch launcher offers a Local Mode retry and stop stays quiet
    assert "Retry now in Local Mode" in start_bat
    assert "-Mode local" in start_bat
    stop_bat = STOP_BAT.read_text(encoding="ascii")
    assert "-Stop -NoPause" in stop_bat


def test_windows_messages_fallback_and_catalog_cover_each_other():
    """Ensures the embedded fallback and RU/EN catalog contain the same key set."""
    catalog = json.loads(MESSAGES_FILE.read_text(encoding="utf-8"))
    messages_ps = (PS_MODULES_DIR / "messages.ps1").read_text(encoding="ascii")
    fallback_keys = set(re.findall(r"^\s{4}([a-z0-9_]+)\s*=", messages_ps, flags=re.MULTILINE))
    assert fallback_keys, "Expected fallback message keys"
    for lang in ("ru", "en"):
        missing = sorted(fallback_keys - set(catalog[lang].keys()))
        assert not missing, f"Fallback keys missing from '{lang}' catalog: {missing}"


def test_powershell_uses_bomless_utf8_and_valid_python_probe():
    """Verifies BOM-less UTF8, valid embedded Python probe, and audit fix invariants."""
    entry_text = PS_SCRIPT.read_text(encoding="ascii")
    common_text = (PS_MODULES_DIR / "common.ps1").read_text(encoding="ascii")
    docker_text = (PS_MODULES_DIR / "docker.ps1").read_text(encoding="ascii")
    local_text = (PS_MODULES_DIR / "local_python.ps1").read_text(encoding="ascii")

    assert "$OutputEncoding = $Utf8NoBom" in entry_text
    assert "$OutputEncoding = [System.Text.Encoding]::UTF8" not in entry_text
    assert "Save-ProcessEnvVars" in entry_text and "Restore-ProcessEnvVars" in entry_text
    assert 'Msg "prompt_close"' in entry_text
    assert ADMIN_BOOTSTRAP_PY.is_file()

    # Probe code must compile and verify base_prefix so .venv is never chosen as base Python
    probe_match = re.search(r'\$probeCode\s*=\s*"([^"]+)"', local_text)
    assert probe_match is not None
    ast.parse(probe_match.group(1))
    assert "sys.prefix == sys.base_prefix" in probe_match.group(1)

    # Audit fixes & progress bar invariants
    assert "3010" in local_text
    assert "ExclusiveAddressUse" in common_text
    assert "$req.Proxy = $null" in common_text
    assert "Show-InlineProgress" in common_text
    assert "Complete-InlineProgress" in common_text
    assert "Invoke-ProcessWithProgress" in common_text
    assert "Test-DockerProcessesAlive" in docker_text
    assert "$checkRes.ExitCode -ne 0" in local_text


def test_windows_setup_supports_local_fallback_and_stop():
    """Verifies unsupported-Docker detection, Python fallback, and batch stop script wiring."""
    all_ps = "\n".join(p.read_text(encoding="ascii") for p in _all_ps_files())
    assert "Test-DockerSupport" in all_ps
    assert "Ensure-Python312" in all_ps
    assert "Start-LocalFlowdowServer" in all_ps
    assert "django.db.backends.sqlite3" in all_ps
    assert "--noreload" in all_ps
    assert "admin_bootstrap.py" in all_ps

    start_bat = START_BAT.read_text(encoding="ascii")
    stop_bat = STOP_BAT.read_text(encoding="ascii")
    assert "windows_setup.ps1" in start_bat
    assert "start_windows.bat" in stop_bat and "-Stop" in stop_bat

    gitattributes = (BASE_DIR / ".gitattributes").read_text(encoding="utf-8")
    assert "*.bat text eol=crlf" in gitattributes
    assert "*.ps1 text eol=crlf" in gitattributes


def test_windows_setup_resilience_guards_and_first_run_fixes():
    """Verifies path quoting, env isolation, non-admin outdated-Docker skip, and crash-loop checks."""
    common_text = (PS_MODULES_DIR / "common.ps1").read_text(encoding="ascii")
    docker_text = (PS_MODULES_DIR / "docker.ps1").read_text(encoding="ascii")
    local_text = (PS_MODULES_DIR / "local_python.ps1").read_text(encoding="ascii")
    setup_text = PS_SCRIPT.read_text(encoding="ascii")

    # Path-with-spaces argument quoting and safe port/env parsing
    assert "function Format-WindowsCommandLineArgs" in common_text
    assert "function Get-EnvIntValue" in common_text
    assert "function Clear-ConflictingEnvVars" in common_text
    assert "Clear-ConflictingEnvVars" in setup_text
    assert "PYTHONHOME" in common_text and "PYTHONPATH" in common_text
    assert "0xFEFF" in common_text
    assert "curl.exe" in common_text

    # Outdated/disabled Docker without admin does not trigger UAC or 180s dead waits
    assert "Test-DockerServiceDisabled" in docker_text
    assert "Test-DockerMissingDockerUsersGroup" in docker_text
    assert "Test-SameProjectDirectory" in docker_text
    assert "RestartCount" in docker_text
    assert "Ensure-LinuxContainersMode" in docker_text

    # Local venv self-healing, sqlite fallback on postgres migrate error, and valid import check
    assert "New-LocalVenvAndPip" in local_text
    assert "warn_venv_recreate_pip" in local_text
    assert "warn_local_pg_fallback" in local_text
    import_match = re.search(r'\$importCheck\s*=\s*"([^"]+)"', local_text)
    assert import_match is not None
    ast.parse(import_match.group(1))


@pytest.mark.django_db
def test_admin_bootstrap_check_and_create_handles_bom_and_validation(capsys, monkeypatch):
    """Tests admin_bootstrap check/create flows including BOM tolerance and error codes."""
    assert admin_bootstrap.main(["--check"]) == 0
    assert capsys.readouterr().out.strip() == "NO"

    weak_json = json.dumps(
        {"username": "winadmin", "email": "admin@flowdow.local", "password": "123"}
    )
    weak_b64 = base64.b64encode(weak_json.encode("utf-8")).decode("ascii")
    monkeypatch.setenv("FLOWDOW_ADMIN_PAYLOAD_B64", weak_b64)
    assert admin_bootstrap.main(["--create"]) == 2
    assert "VALIDATION_ERROR:" in capsys.readouterr().out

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

    assert admin_bootstrap.main(["--check"]) == 0
    assert capsys.readouterr().out.strip() == "YES"

    assert admin_bootstrap.main(["--create"]) == 3
    assert "USERNAME_EXISTS" in capsys.readouterr().out
