"""Build the local, Word-only subset before collectstatic. No runtime downloads."""

import argparse
import base64
import hashlib
import json
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "static/vendor/onlyoffice"
REPO = "https://github.com/sweetwisdom/onlyoffice-web-local.git"
REV = "075da64d993c6dc5d4920902410a71bf9782d308"
LOCALE = "https://raw.githubusercontent.com/ONLYOFFICE/web-apps/1323afd3/apps/documenteditor/main/locale/ru.json"
RU_DIGEST = "0d085691f1bf3c73bad5ecda73fcd1dfbf399405cf5885cf54f8d8293e496c38"
PATTERNS = """/public/LICENSE.txt
/public/vendor/*.json
/public/vendor/web-apps/apps/api/documents/api.js
/public/vendor/web-apps/apps/common/
/public/vendor/web-apps/apps/documenteditor/main/
/public/vendor/web-apps/vendor/
!/public/vendor/web-apps/vendor/monaco/
/public/vendor/sdkjs/common/
/public/vendor/sdkjs/word/
!/public/vendor/sdkjs/common/Images/fonts*
/public/vendor/sdkjs/common/Images/fonts_thumbnail.png.bin
/public/vendor/sdkjs/common/Images/fonts_thumbnail@*.png.bin
!/public/vendor/**/ie/
!*.map
"""
FONTS = [*range(55, 63), *range(67, 71), 100, *range(104, 113)]
FAMILIES = {
    "Arial": "Liberation Sans",
    "Asana Math": "Asana Math",
    "ASCW3": "ASCW3",
    "Caladea": "Caladea",
    "Calibri": "Carlito",
    "Carlito": "Carlito",
    "Courier New": "Liberation Mono",
    "Liberation Mono": "Liberation Mono",
    "Liberation Sans": "Liberation Sans",
    "Liberation Serif": "Liberation Serif",
    "Times New Roman": "Liberation Serif",
}


def checkout(path: Path) -> None:
    def git(*args: str, data: str | None = None) -> None:
        subprocess.run(["git", *args], cwd=path, text=True, input=data, check=True)

    git("init", "--quiet")
    git("config", "core.autocrlf", "false")
    git("remote", "add", "origin", REPO)
    git("config", "remote.origin.promisor", "true")
    git("config", "remote.origin.partialclonefilter", "blob:none")
    git("fetch", "--depth=1", "--filter=blob:none", "origin", REV)
    paths = PATTERNS + "".join(f"/public/vendor/fonts/{index:03d}\n" for index in FONTS)
    git("sparse-checkout", "set", "--no-cone", "--stdin", data=paths)
    git("checkout", "--detach", REV)


def font_index(path: Path) -> None:
    """Keep the font files and compact the menu to just the installed families."""
    content = path.read_text(encoding="utf-8-sig")
    source = re.search(r'__fonts_infos"\] = (.*?);', content, re.S)
    assert source
    names = {row[0]: row[1:] for row in json.loads(source[1])}
    rows = [[alias, *names[family]] for alias, family in FAMILIES.items()]
    # Preserve the original menu preview indices in the upstream thumbnail sprites.
    previews = [list(names).index(name) for name in FAMILIES]
    sdk = path.parents[1] / "word/sdk-all.js"
    text = sdk.read_text(encoding="utf-8")
    marker = "new CFontInfo(info[0], i, info[1]"
    assert text.count(marker) == 1
    sdk.write_text(
        text.replace(marker, f"new CFontInfo(info[0], {previews}[i], info[1]"), encoding="utf-8"
    )
    content = content.replace(source[1], json.dumps(rows))
    content = re.sub(
        r'__fonts_ranges"\] = .*?;', '__fonts_ranges"] = [0,65535,0];', content, flags=re.S
    )
    # Format v2 has a count followed by length-prefixed per-face records.
    # The fallback matcher must never choose a face omitted from the local subset.
    encoded = re.search(r'g_fonts_selection_bin"\] = "(.*?)"', content)[1]
    binary = base64.b64decode(encoded)
    offset = 4
    records = []
    for _ in range(int.from_bytes(binary[:4], "little")):
        size, length = struct.unpack_from("<II", binary, offset)
        family = binary[offset + 8 : offset + 8 + length].decode()
        if family in FAMILIES:
            records.append(binary[offset : offset + size])
        offset += size
    metadata = struct.pack("<I", len(records)) + b"".join(records)
    content = content.replace(encoded, base64.b64encode(metadata).decode())
    path.write_text(content, encoding="utf-8")


def build(source: Path, destination: Path, locale: bytes) -> None:
    if hashlib.sha256(locale).hexdigest() != RU_DIGEST:
        raise ValueError("Unexpected ONLYOFFICE locale file")
    vendor = source / "public/vendor"
    expected = {f"{number:03d}" for number in FONTS}
    if {path.name for path in (vendor / "fonts").iterdir()} != expected:
        raise ValueError("Expected the pinned, sparse Word-only checkout")
    shutil.copytree(vendor, destination)
    shutil.copy2(source / "public/LICENSE.txt", destination)
    shutil.copytree(ROOT / "scripts/onlyoffice", destination / "licenses")
    shutil.copy2(__file__, destination / "licenses/install_onlyoffice.py.txt")
    # No dictionaries are distributed. Don't advertise languages to the spell/hyphenation workers.
    word = destination / "sdkjs/word/sdk-all-min.js"
    code = word.read_text(encoding="utf-8")
    languages = "this.languages = AscCommon.spellcheckGetLanguages();"
    assert code.count(languages) == 1
    code = code.replace(languages, "this.languages = {};")
    map_to_names = "this._mapToNames = AscCommon.spellcheckGetLanguages();"
    assert code.count(map_to_names) == 2
    code = code.replace(map_to_names, "this._mapToNames = {};")
    word.write_text(code, encoding="utf-8")
    sw_script = destination / "sdkjs/common/serviceworker/document_editor_service_worker.js"
    sw_script.unlink(missing_ok=True)
    api = destination / "web-apps/apps/api/documents/api.js"
    api.write_text(
        api.read_text(encoding="utf-8").replace('iframe.setAttribute("onmousewheel","");', ""),
        encoding="utf-8",
    )
    main = destination / "web-apps/apps/documenteditor/main"
    (main / "locale/ru.json").write_bytes(locale)
    font_index(destination / "sdkjs/common/AllFonts.js")
    # Isolate the runtime's inline code from Flowdow's strict page policy.
    # Restrict resource requests to this installation and in-memory document URLs.
    policy = (
        "default-src 'self' blob: data:; script-src 'self' 'unsafe-inline' 'unsafe-eval' blob:; "
        "style-src 'self' 'unsafe-inline'; connect-src 'self' blob: data:; "
        "object-src 'none'; base-uri 'none'; form-action 'none'"
    )
    for page_name in ("index.html", "index_loader.html"):
        page = main / page_name
        if not page.is_file():
            continue
        html = page.read_text(encoding="utf-8")
        html = re.sub(r"^\+function registerServiceWorker.*$", "", html, flags=re.M)
        if "Content-Security-Policy" not in html:
            html = html.replace(
                "<head>", f'<head><meta http-equiv="Content-Security-Policy" content="{policy}">'
            )
        page.write_text(html, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    if TARGET.exists():
        raise SystemExit(f"Target already exists: {TARGET}")
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp)
        checkout(source)
        with urlopen(LOCALE, timeout=45) as response:
            locale = response.read()
        build(source, source / "prepared", locale)
        shutil.move(source / "prepared", TARGET)


if __name__ == "__main__":
    main()
