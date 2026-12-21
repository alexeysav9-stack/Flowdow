"""Integration tests for DOCX authoring, scoped headers, and versioning."""

from io import BytesIO
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from docx import Document

from apps.core.template_security import render_docx_safely
from apps.data_sources.services import DataSourceService
from apps.documents.models import DocumentType
from apps.mapping.services import MappingService
from apps.mapping.variables import column_fields
from apps.templates_manager.models import Template, TemplateStatus
from tests.conftest import make_uploaded_csv, make_uploaded_docx

pytestmark = pytest.mark.django_db
editor = reverse("templates_manager:editor")
blank = reverse("templates_manager:blank")
tables = reverse("templates_manager:tables")
custom = reverse("templates_manager:field_name")


@pytest.fixture
def operator(client, standard_user, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    settings.ONLYOFFICE_ENABLED = True
    client.force_login(standard_user)
    return client


def create_table(owner, name="Сотрудники"):
    return DataSourceService.create_data_source(
        name=name,
        uploaded_file=make_uploaded_csv(rows=[["ФИО", "Дата приёма"], ["Алексей", "01.01.2026"]]),
        user=owner,
    )


def payload(**extra):
    return {
        "name": "Справка",
        "status": "active",
        "file": make_uploaded_docx(paragraphs=["{{ ФИО }} с {{ Дата_приёма }}"]),
        **extra,
    }


def test_permissions_and_csrf(client, viewer_user, standard_user):
    fields = reverse("templates_manager:fields", args=[1])
    assert client.get(editor).status_code == 302
    client.force_login(viewer_user)
    for path in [editor, blank, fields, tables, reverse("templates_manager:edit", args=[1])]:
        assert client.get(path).status_code == 403
    assert client.post(custom, {"label": "ФИО"}).status_code == 403
    assert client.post(editor, payload()).status_code == 403
    csrf = Client(enforce_csrf_checks=True)
    csrf.force_login(standard_user)
    assert csrf.post(editor, payload()).status_code == 403
    assert not Template.objects.exists()


def test_catalog_and_a4(operator, settings):
    catalog = reverse("templates_manager:list")
    assert editor in operator.get(catalog).content.decode()
    page = operator.get(editor)
    assert settings.ONLYOFFICE_API in page.content.decode()
    assert "no-store" in page["Cache-Control"]
    document = Document(BytesIO(operator.get(blank).content))
    assert document.paragraphs[0].text == ""
    assert round(document.sections[0].page_width.mm) == 210
    settings.ONLYOFFICE_ENABLED = False
    html = operator.get(catalog).content.decode()
    assert editor not in html
    assert reverse("templates_manager:upload") in html


def test_only_visible_headers_are_sent(operator, standard_user, other_operator_user):
    own = create_table(standard_user)
    other = create_table(other_operator_user, "Чужая")
    html = operator.get(editor, {"data_source": own.pk}).content.decode()
    assert own.name in html and other.name not in html and "Алексей" not in html
    visible = operator.get(tables).json()["tables"]
    assert [item["pk"] for item in visible] == [own.pk]
    assert operator.get(visible[0]["url"]).json() == {"ФИО": "ФИО", "Дата_приёма": "Дата приёма"}
    assert operator.get(reverse("templates_manager:fields", args=[other.pk])).status_code == 404
    assert operator.post(editor, payload(data_source=other.pk)).status_code == 400
    assert not Template.objects.exists()


def test_identifiers_are_distinct_and_renderable(operator):
    headers = ["A B", "A/B", "A_B", "id", "current_date", "not", "!!!", "123", "а" * 170]
    fields = column_fields(headers, {"current_date"})
    assert list(fields.values()) == headers
    assert fields["A_B"] == "A_B" and "current_date" not in fields
    assert all(len(name) <= 150 for name in fields)
    doc = make_uploaded_docx(paragraphs=["{{ " + key + " }}" for key in fields])
    rendered = Document(render_docx_safely(doc, fields))
    assert [p.text for p in rendered.paragraphs] == headers
    assert operator.post(custom, {"label": " Номер договора "}).json()["name"] == "Номер_договора"
    assert operator.post(custom, {"label": " "}).status_code == 400


def test_save_preselects_source_and_suggests_correct_columns(operator, standard_user):
    source = create_table(standard_user)
    response = operator.post(editor, payload(data_source=source.pk))
    assert response.status_code == 200
    template = Template.objects.get()
    assert template.status == TemplateStatus.ACTIVE
    target = urlsplit(response.json()["next"])
    assert target.path == reverse("mapping:create")
    assert parse_qs(target.query) == {
        "template_id": [str(template.pk)],
        "data_source_id": [str(source.pk)],
    }
    preview = MappingService.build_preview_payload(template=template, data_source=source)
    assert {r["name"]: r["source_column"] for r in preview["rows"]} == {
        "ФИО": "ФИО",
        "Дата_приёма": "Дата приёма",
    }


def test_save_new_version_preserves_original(operator, standard_user):
    source = create_table(standard_user)
    assert operator.post(editor, payload()).status_code == 200
    original = Template.objects.get()
    original_bytes = original.file.read()
    edit = reverse("templates_manager:edit", args=[original.pk])
    assert (
        reverse("templates_manager:download", args=[original.pk])
        in operator.get(edit).content.decode()
    )
    data = payload(
        document_type=original.document_type_id,
        data_source=source.pk,
        file=make_uploaded_docx(paragraphs=["Сотрудник {{ ФИО }}"]),
    )
    response = operator.post(edit, data)
    second = Template.objects.get(version=2)
    assert second.status == TemplateStatus.DRAFT
    original.refresh_from_db()
    assert original.status == TemplateStatus.ACTIVE and original.file.read() == original_bytes
    activation = response.json()["next"]
    assert urlsplit(activation).path == reverse("templates_manager:activate", args=[second.pk])
    page = operator.get(activation)
    assert page.context["cancel_url"] == reverse(
        "documents:detail", args=[original.document_type_id]
    )
    assert page.context["next_url"].startswith(reverse("mapping:create"))


def test_bad_files_and_drafts_use_the_upload_rules(operator):
    for file in [
        SimpleUploadedFile("bad.docx", b"bad"),
        make_uploaded_docx(paragraphs=["{{ self }}"]),
    ]:
        response = operator.post(editor, payload(file=file))
        assert response.status_code == 400
        assert response.json()["error"]
    assert not DocumentType.objects.exists()
    response = operator.post(editor, payload(status="draft"))
    template = Template.objects.get()
    assert template.status == TemplateStatus.DRAFT
    assert response.json()["next"] == reverse("documents:detail", args=[template.document_type_id])
