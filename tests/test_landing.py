"""Smoke tests for the standalone Flowdow landing page."""

import csv
import re
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from docx import Document

ROOT = Path(__file__).resolve().parents[1]
LANDING = ROOT / "landing"


class PageLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links = []
        self.ids = set()

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key == "id":
                assert value not in self.ids
                self.ids.add(value)
            if key in {"href", "src"}:
                self.links.append(value)


@pytest.mark.parametrize("filename", ["index.html", "en.html"])
def test_landing_is_self_contained(filename):
    page = PageLinks()
    page.feed((LANDING / filename).read_text(encoding="utf-8"))
    for style in LANDING.glob("*.css"):
        page.links.extend(re.findall(r"url\(([^)]+)\)", style.read_text(encoding="utf-8")))
    for target in page.links:
        if target.startswith("#"):
            assert target[1:] in page.ids, target
        elif not target.startswith("https://"):
            path = (LANDING / target).resolve()
            assert path.is_relative_to(LANDING) and path.is_file(), target


@pytest.mark.parametrize(
    ("language", "archive_name"),
    [("ru", "Flowdow-demo.zip"), ("eng", "Flowdow-demo-en.zip")],
)
def test_downloaded_demo_matches_sample_employees(language, archive_name):
    with (ROOT / f"examples/sample_employees_{language}.csv").open(encoding="utf-8-sig") as source:
        rows = list(csv.reader(source))[1:]

    with ZipFile(LANDING / "assets" / archive_name) as archive:
        for name, row in zip(archive.namelist(), rows, strict=True):
            assert name.endswith(".docx")
            certificate = Document(BytesIO(archive.read(name)))
            assert [r.cells[1].text for r in certificate.tables[0].rows] == row
