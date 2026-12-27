"""Integration tests for DOCX authoring, scoped headers, and versioning."""

from html import escape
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


def test_editor_hardening_edges(operator, monkeypatch):
    # Blank document should never be cached (language-dependent w:lang).
    blank_resp = operator.get(blank)
    assert blank_resp.status_code == 200
    assert "no-store" in blank_resp["Cache-Control"]
    doc = Document(BytesIO(blank_resp.content))
    normal_rfonts = doc.styles["Normal"].element.find(
        ".//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}rFonts"
    )
    assert (
        normal_rfonts.attrib.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}cs")
        == "Times New Roman"
    )

    # Punctuation-only labels must be rejected instead of silently turning into "field".
    assert operator.post(custom, {"label": "!!!"}).status_code == 400
    assert operator.post(custom, {"label": "123"}).json()["name"] == "field_123"

    # POST to /templates/<nonexistent>/edit/ returns 404.
    assert (
        operator.post(reverse("templates_manager:edit", args=[999999]), payload()).status_code
        == 404
    )

    # Unexpected save exceptions return clean JSON 500 without leaking internals.
    def boom(*_args, **_kwargs):
        raise RuntimeError("secret-internal-boom")

    monkeypatch.setattr("apps.templates_manager.editor_views.save_edited_template", boom)
    resp = operator.post(editor, payload())
    assert resp.status_code == 500
    assert "secret-internal-boom" not in resp.content.decode()
    assert resp.json()["error"]


def test_activate_confirm_distinguishes_mapping_next_and_doc_type_link(operator, standard_user):
    source = create_table(standard_user)
    assert operator.post(editor, payload()).status_code == 200
    first = Template.objects.get()
    MappingService.create_or_update_mapping_config(
        name="Схема v1",
        template=first,
        data_source=source,
        rules_data=[
            {"template_variable": "ФИО", "source_column": "ФИО", "required": True},
            {"template_variable": "Дата_приёма", "source_column": "Дата приёма", "required": True},
        ],
        user=standard_user,
    )
    edit_url = reverse("templates_manager:edit", args=[first.pk])
    resp = operator.post(
        edit_url,
        payload(
            document_type=first.document_type_id,
            data_source=source.pk,
            file=make_uploaded_docx(paragraphs=["{{ ФИО }} — {{ Дата_приёма }}"]),
        ),
    )
    second = Template.objects.get(version=2)
    activate_url = resp.json()["next"]
    confirm_page = operator.get(activate_url)
    assert confirm_page.context["next_is_mapping"] is True
    assert confirm_page.context["doc_type_url"] == reverse(
        "documents:detail", args=[first.document_type_id]
    )
    activated_resp = operator.post(
        reverse("templates_manager:activate", args=[second.pk]),
        {
            "expected_active_id": str(first.pk),
            "confirm_preview": "1",
            "next": confirm_page.context["next_url"],
        },
        follow=True,
    )
    html = activated_resp.content.decode()
    assert escape(confirm_page.context["next_url"]) in html
    assert confirm_page.context["doc_type_url"] in html
    assert "Перейти к настройке сопоставления" in html
    assert "Вернуться к типу документа" in html
