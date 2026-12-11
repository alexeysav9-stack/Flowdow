"""Regression tests for choosing exact batch records across pages and filters."""

import io
import re
import zipfile

import pytest
from django.urls import reverse
from docx import Document

from apps.data_sources.services import DataSourceService
from apps.documents.models import DocumentType
from apps.generation.models import BatchStatus, GenerationBatch
from apps.generation.selection_services import WizardSelection
from apps.mapping.services import MappingService
from apps.templates_manager.models import TemplateStatus
from apps.templates_manager.services import TemplateService
from tests.conftest import make_uploaded_csv, make_uploaded_docx


def create_mapping(user, row_count=150):
    doc_type = DocumentType.objects.create(name="Выбор записей мастера")
    template = TemplateService.create_template_version(
        doc_type, make_uploaded_docx("selection.docx", ["Запись {{ name }}"]), user=user
    )
    rows = [["Имя", "Группа"]] + [
        [f"Испытуемый {number:03}", "Участники" if number <= 40 else ""]
        for number in range(1, row_count + 1)
    ]
    source = DataSourceService.create_data_source(
        name="Таблица выбора",
        uploaded_file=make_uploaded_csv("selection.csv", rows),
        user=user,
    )
    return MappingService.create_or_update_mapping_config(
        name="Схема выбора",
        template=template,
        data_source=source,
        rules_data=[{"template_variable": "name", "source_column": "Имя", "required": True}],
        user=user,
    )


@pytest.fixture
def wizard(client, admin_user):
    mapping = create_mapping(admin_user)
    client.force_login(admin_user)
    return mapping, client.get(reverse("generation:wizard"), {"mapping_id": mapping.pk})


def post_selection(client, page, *, checked_rows=None, follow=True, **fields):
    context = page.context
    checked_ids = (
        [record.pk for record in context["records"] if record.pk in context["selected_ids"]]
        if checked_rows is None
        else list(checked_rows)
    )
    return client.post(
        reverse("generation:wizard"),
        {
            "mapping_id": context["selected_mapping"].pk,
            "draft": context["draft_id"],
            "page_token": context["page_token"],
            "record_ids": checked_ids,
            **fields,
        },
        follow=follow,
    )


def test_wizard_launches_exact_rows_101_and_150_after_paging_and_filtering(client, wizard):
    mapping, page = wizard
    ids = dict(mapping.data_source.records.values_list("row_number", "pk"))
    assert len(page.context["records"]) == 25
    assert page.context["selected_count"] == 0

    page = post_selection(client, page, target_page=5)
    assert page.context["records"][0].row_number == 101
    page = post_selection(client, page, target_page=6, checked_rows=[ids[101]])
    assert page.context["records"][-1].row_number == 150
    assert page.context["selected_count"] == 1
    assert page.context["hidden_by_filter_count"] == 0

    page = post_selection(
        client, page, action="search", search="иСПЫТУЕМЫЙ 150", checked_rows=[ids[150]]
    )
    assert [record.row_number for record in page.context["records"]] == [150]
    assert page.context["selected_ids"] == {ids[101], ids[150]}
    assert page.context["hidden_by_filter_count"] == 1

    page = post_selection(client, page, action="search", search="Нет совпадений")
    assert page.context["records"] == []
    assert page.context["selected_count"] == 2
    assert page.context["hidden_by_filter_count"] == 2
    page = post_selection(client, page, action="search", search="Испытуемый 101")
    assert page.context["selected_on_page"] == 1
    assert page.context["hidden_by_filter_count"] == 1

    response = post_selection(client, page, action="launch", follow=False)
    batch = GenerationBatch.objects.get(mapping_config=mapping)
    assert response.url == reverse("generation:detail", args=[batch.pk])
    assert batch.total_records == batch.successful_records == 2
    assert set(batch.documents.values_list("data_record__row_number", flat=True)) == {101, 150}

    download = client.get(reverse("generation:download_zip", args=[batch.pk]))
    assert download.status_code == 200
    with zipfile.ZipFile(io.BytesIO(b"".join(download.streaming_content))) as archive:
        rendered = [Document(io.BytesIO(archive.read(name))) for name in archive.namelist()]
        assert sorted(doc.paragraphs[0].text for doc in rendered) == [
            "Запись Испытуемый 101",
            "Запись Испытуемый 150",
        ]


def test_wizard_select_matches_replaces_selection_and_clear_stays_empty(client, wizard):
    mapping, page = wizard
    ids = dict(mapping.data_source.records.values_list("row_number", "pk"))
    page = post_selection(client, page, target_page=4)
    page = post_selection(client, page, action="search", search="участники", checked_rows=[ids[80]])
    assert page.context["hidden_by_filter_count"] == 1
    assert 'id="wizardVisibleCount">25<' in page.content.decode()

    page = post_selection(client, page, action="select_matches")
    assert page.context["selected_ids"] == {ids[number] for number in range(1, 41)}
    assert page.context["hidden_by_filter_count"] == 0
    page = post_selection(client, page, target_page=2)
    assert page.context["selected_on_page"] == 15

    page = post_selection(client, page, action="select_all")
    assert page.context["selected_count"] == 150
    assert page.context["hidden_by_filter_count"] == 110
    page = post_selection(client, page, action="clear")
    assert page.context["selected_count"] == 0
    assert re.search(r'<button[^>]*id="wizardLaunch"[^>]* disabled', page.content.decode())
    assert "Выберите хотя бы одну строку." in page.content.decode()

    page = post_selection(client, page, action="launch", select_all="1")
    assert page.context["selected_ids"] == set()
    assert page.context["search_query"] == "участники"
    assert page.context["record_page"].number == 2
    assert "Не выбрано ни одной строки данных для генерации." in page.content.decode()
    assert "alert-danger" in page.content.decode()
    assert not GenerationBatch.objects.exists()


def test_wizard_keeps_selection_when_generation_validation_fails(client, wizard):
    mapping, page = wizard
    last_id = mapping.data_source.records.get(row_number=150).pk
    page = post_selection(client, page, action="search", search="Испытуемый 150")
    mapping.template.status = TemplateStatus.ARCHIVED
    mapping.template.save(update_fields=["status"])

    page = post_selection(client, page, action="launch", checked_rows=[last_id])
    assert page.context["search_query"] == "Испытуемый 150"
    assert page.context["selected_ids"] == {last_id}
    assert page.context["selected_on_page"] == 1
    assert page.context["is_valid"] is False
    assert not GenerationBatch.objects.exists()


def test_wizard_refuses_to_launch_when_an_off_page_record_was_deleted(client, wizard):
    mapping, page = wizard
    ids = dict(mapping.data_source.records.values_list("row_number", "pk"))
    page = post_selection(client, page, target_page=6, checked_rows=[ids[1]])
    mapping.data_source.records.filter(pk=ids[1]).delete()

    page = post_selection(client, page, action="launch", checked_rows=[ids[150]])
    assert page.context["selected_ids"] == {ids[150]}
    assert "Часть выбранных записей больше недоступна." in page.content.decode()
    assert not GenerationBatch.objects.exists()


def test_wizard_can_restore_selection_after_a_batch_with_row_errors(client, wizard):
    mapping, page = wizard
    last = mapping.data_source.records.get(row_number=150)
    last.data["Имя"] = ""
    last.save(update_fields=["data"])
    page = post_selection(client, page, action="search", search="150")
    draft = page.context["draft_id"]

    response = post_selection(client, page, action="launch", checked_rows=[last.pk], follow=False)
    batch = GenerationBatch.objects.get(mapping_config=mapping)
    assert response.url == reverse("generation:detail", args=[batch.pk])
    assert batch.status == BatchStatus.FAILED

    page = client.get(reverse("generation:wizard"), {"mapping_id": mapping.pk, "draft": draft})
    assert page.context["selected_ids"] == {last.pk}
    assert page.context["search_query"] == "150"


def test_wizard_rejects_stale_pages_and_ids_outside_the_rendered_page(client, wizard):
    mapping, first = wizard
    ids = dict(mapping.data_source.records.values_list("row_number", "pk"))
    page = post_selection(client, first, action="launch", checked_rows=[ids[150]])
    assert page.context["selected_count"] == 0
    assert "На странице есть недоступные записи." in page.content.decode()

    page = post_selection(client, page, target_page=6, checked_rows=[ids[1]])
    stale = post_selection(client, first, action="launch", checked_rows=[ids[2]])
    assert stale.context["record_page"].number == 6
    assert stale.context["selected_ids"] == {ids[1]}
    assert "Страница выбора устарела." in stale.content.decode()
    assert not GenerationBatch.objects.exists()


@pytest.mark.django_db
def test_wizard_searches_past_5000_and_resolves_bulk_ids_in_bounded_queries(client, admin_user):
    mapping = create_mapping(admin_user, row_count=5_051)
    client.force_login(admin_user)
    page = client.get(reverse("generation:wizard"), {"mapping_id": mapping.pk})

    page = post_selection(client, page, action="search", search="ИСПЫТУЕМЫЙ 5051")
    assert [record.row_number for record in page.context["records"]] == [5051]
    page = post_selection(client, page, action="select_all")
    assert page.context["selected_count"] == 5_051
    assert page.context["hidden_by_filter_count"] == 5_050

    selection = WizardSelection(client.session, mapping, page.context["draft_id"])
    records = selection.records_for_launch()
    assert records.count() == 5_051
    assert [record.row_number for record in records] == list(range(1, 5_052))
