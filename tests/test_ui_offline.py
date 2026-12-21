"""Regression checks for the local UI and guided document flow."""

import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from django.urls import reverse

from apps.data_sources.services import DataSourceService
from apps.documents.models import DocumentType
from apps.generation.preflight_services import format_record_identifier_display
from apps.templates_manager.services import TemplateService
from tests.conftest import make_uploaded_csv, make_uploaded_docx

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "static"


def test_ui_files_are_self_contained():
    """Catch missing app assets and remote CSS fonts or imports before packaging."""
    for template in (ROOT / "templates").rglob("*.html"):
        html = template.read_text(encoding="utf-8")
        assert not re.search(
            r"""<(?:script|img|link|source|iframe)\b[^>]*\b(?:src|href|srcset)=["'](?:https?:)?//""",
            html,
            re.IGNORECASE,
        ), template
        for path in re.findall(r"""{% static ['"]([^'"]+)['"] %}""", html):
            assert (STATIC / path).is_file(), (template, path)
    for css in (STATIC / "css").glob("*.css"):
        source = css.read_text(encoding="utf-8")
        assert "@import" not in source
        for path in re.findall(r"""url\(['"]?([^'")]+)""", source):
            if path.startswith("data:"):
                continue
            url = urlsplit(path)
            assert not url.scheme and not url.netloc, (css, path)
            file = (css.parent / url.path).resolve()
            assert file.is_relative_to(STATIC) and file.is_file(), (css, file)
    assert (STATIC / "vendor/onest/OFL.txt").is_file()


@pytest.mark.django_db
def test_next_step_uses_only_visible_tables(client, standard_user, other_operator_user):
    doc_type = DocumentType.objects.create(name="Справка")
    template = TemplateService.create_template_version(
        doc_type,
        make_uploaded_docx("demo.docx", ["{{ name }}"]),
        name="Справка",
        user=standard_user,
    )
    detail = reverse("documents:detail", args=[doc_type.pk])
    link = f"{reverse('mapping:create')}?template_id={template.pk}"
    upload = reverse("data_sources:upload")
    client.force_login(standard_user)
    DataSourceService.create_data_source(
        name="Чужая", uploaded_file=make_uploaded_csv("other.csv"), user=other_operator_user
    )
    html = client.get(detail).content.decode()
    assert upload in html and link not in html

    DataSourceService.create_data_source(
        name="Моя", uploaded_file=make_uploaded_csv("mine.csv"), user=standard_user
    )
    html = client.get(detail).content.decode()
    assert upload not in html and link in html


def test_generated_row_name_is_not_repeated():
    assert format_record_identifier_display("Row #3 (Иванов (ИТ))", 3) == ("Иванов (ИТ)", True)
    assert format_record_identifier_display("Row #3 (Иванов)", None) == ("Row #3 (Иванов)", False)
    assert format_record_identifier_display("Архив 2024", 3) == ("Архив 2024", True)
