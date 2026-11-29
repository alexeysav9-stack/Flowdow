"""Verification tests for Windows launcher and PowerShell setup scripts."""

import ast
import json
import re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = BASE_DIR / "scripts"
PS_SCRIPT = SCRIPTS_DIR / "windows_setup.ps1"
MESSAGES_FILE = SCRIPTS_DIR / "windows_setup_messages.json"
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


def test_embedded_python_snippets_are_syntactically_valid():
    """Compiles embedded Python snippets inside windows_setup.ps1 to catch syntax errors."""
    ps_text = PS_SCRIPT.read_text(encoding="ascii")

    here_strings = re.findall(
        r'\$(?:checkPyRaw|createPyRaw)\s*=\s*@"\r?\n(.*?)\r?\n"@',
        ps_text,
        flags=re.DOTALL,
    )
    assert len(here_strings) == 2
    for snippet in here_strings:
        ast.parse(snippet)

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

    start_bat = START_BAT.read_text(encoding="ascii")
    stop_bat = STOP_BAT.read_text(encoding="ascii")
    assert "windows_setup.ps1" in start_bat
    assert "start_windows.bat" in stop_bat and "-Stop" in stop_bat

    gitattributes = (BASE_DIR / ".gitattributes").read_text(encoding="utf-8")
    assert "*.bat text eol=crlf" in gitattributes
    assert "*.ps1 text eol=crlf" in gitattributes
