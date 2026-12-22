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
    assert [row["row_number"] for row in page.context["sample_previews"]] == [101, 150]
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

    # Unconfirmed launch with invalid rows does not create a batch and preserves selection
    blocked = post_selection(client, page, action="launch", checked_rows=[last.pk])
    assert not GenerationBatch.objects.exists()
    assert blocked.context["selected_ids"] == {last.pk}

    response = post_selection(
        client,
        blocked,
        action="launch",
        checked_rows=[last.pk],
        confirm_partial="1",
        follow=False,
    )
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


@pytest.mark.django_db
def test_ux05_preflight_four_of_five_and_unified_batch_outcome(client, standard_user):
    """UX-05 + Finding #1: Pre-flight checks exact selected rows, isolates row 4, and aligns batch display."""
    doc_type = DocumentType.objects.create(name="Справка о зарплате")
    template = TemplateService.create_template_version(
        doc_type,
        make_uploaded_docx(
            "salary.docx",
            ["Сотрудник {{ full_name }} · Оклад {{ salary }} · Дата {{ current_date }}"],
        ),
        name="Справка оклад",
        user=standard_user,
    )
    rows = [
        ["ФИО", "Оклад"],
        ["Иванов <А&Б>", "100000"],
        ["Петрова Мария", "120000"],
        ["Сидоров Алексей", "150000"],
        ["Козлова Анна", ""],
        ["Смирнов Дмитрий", "110000"],
    ]
    source = DataSourceService.create_data_source(
        name="Сотрудники 5",
        uploaded_file=make_uploaded_csv("five.csv", rows),
        user=standard_user,
    )
    mapping = MappingService.create_or_update_mapping_config(
        name="Схема оклада",
        template=template,
        data_source=source,
        rules_data=[
            {"template_variable": "full_name", "source_column": "ФИО", "required": True},
            {"template_variable": "salary", "source_column": "Оклад", "required": True},
            {"template_variable": "current_date", "source_column": "", "required": False},
        ],
        user=standard_user,
    )

    client.force_login(standard_user)
    page = client.get(reverse("generation:wizard"), {"mapping_id": mapping.pk})
    html_initial = page.content.decode("utf-8")
    assert "Правила схемы проверены." in html_initial
    assert not page.context["sample_previews"]
    assert "Скачать пробный DOCX" not in html_initial
    assert "Конфигурация проверена и готова к генерации." not in html_initial

    ids = dict(source.records.values_list("row_number", "pk"))
    preflight_url = reverse("generation:wizard_preflight")

    # 1. Selecting rows 1 and 5 has zero errors and leaves no batch/files
    res_1_5 = client.post(
        preflight_url,
        {
            "mapping_id": mapping.pk,
            "draft": page.context["draft_id"],
            "page_token": page.context["page_token"],
            "record_ids": [ids[1], ids[5]],
        },
    )
    assert res_1_5.status_code == 200
    assert res_1_5.json() == {
        "total_count": 2,
        "valid_count": 2,
        "invalid_count": 0,
        "truncated": False,
        "issues": [],
    }
    assert not GenerationBatch.objects.exists()

    # 2. Selecting all 5 identifies row 4 and column «Оклад» without creating a batch
    res_all_5 = client.post(
        preflight_url,
        {
            "mapping_id": mapping.pk,
            "draft": page.context["draft_id"],
            "page_token": page.context["page_token"],
            "record_ids": [ids[1], ids[2], ids[3], ids[4], ids[5]],
        },
    )
    assert res_all_5.status_code == 200
    payload_5 = res_all_5.json()
    assert payload_5["total_count"] == 5
    assert payload_5["valid_count"] == 4
    assert payload_5["invalid_count"] == 1
    assert payload_5["issues"][0]["row_number"] == 4
    assert payload_5["issues"][0]["variable"] == "salary"
    assert payload_5["issues"][0]["source_column"] == "Оклад"
    assert not GenerationBatch.objects.exists()

    # 3. Unconfirmed launch with all 5 rows blocks batch creation
    blocked = post_selection(
        client,
        page,
        action="launch",
        checked_rows=[ids[1], ids[2], ids[3], ids[4], ids[5]],
    )
    assert not GenerationBatch.objects.exists()
    assert blocked.context["preflight"].invalid_count == 1
    assert "Козлова Анна" in blocked.content.decode("utf-8")

    # 4. Exclude invalid leaves 4 valid rows
    excluded = post_selection(
        client,
        blocked,
        action="exclude_invalid",
        checked_rows=[ids[1], ids[2], ids[3], ids[4], ids[5]],
    )
    assert excluded.context["selected_ids"] == {ids[1], ids[2], ids[3], ids[5]}
    assert excluded.context["preflight"].invalid_count == 0
    assert not GenerationBatch.objects.exists()

    # 5. Re-select all 5 and explicitly confirm 4-of-5 launch
    all_page = post_selection(client, excluded, action="select_all")
    launch_res = post_selection(
        client,
        all_page,
        action="launch",
        checked_rows=[ids[1], ids[2], ids[3], ids[4], ids[5]],
        confirm_partial="1",
        follow=False,
    )
    batch = GenerationBatch.objects.get(mapping_config=mapping)
    assert launch_res.url == reverse("generation:detail", args=[batch.pk])
    assert (batch.total_records, batch.successful_records, batch.failed_records) == (5, 4, 1)

    # Verify ZIP contains exactly 4 valid DOCX and preserves Cyrillic + XML special characters
    dl_zip = client.get(reverse("generation:download_zip", args=[batch.pk]))
    with zipfile.ZipFile(io.BytesIO(b"".join(dl_zip.streaming_content))) as archive:
        assert len(archive.namelist()) == 4
        texts = [
            Document(io.BytesIO(archive.read(name))).paragraphs[0].text
            for name in archive.namelist()
        ]
        assert any("Иванов <А&Б>" in text for text in texts)
        assert not any("Козлова Анна" in text for text in texts)

    # Dashboard, History, and Detail all display unified 4-of-5 summary
    for url in (
        reverse("core:dashboard"),
        reverse("generation:history"),
        reverse("generation:detail", args=[batch.pk]),
    ):
        body = client.get(url).content.decode("utf-8")
        assert "Завершено с ошибками" in body
        assert "Готовы 4 из 5 документов" in body
        assert "1 строка с ошибкой" in body
        assert "5 / 5" not in body

    detail_body = client.get(reverse("generation:detail", args=[batch.pk])).content.decode("utf-8")
    assert "4 файла" in detail_body or "4 файлов" in detail_body


def test_trial_and_batch_use_selected_row_and_saved_format(client, wizard):
    mapping, _ = wizard
    record = mapping.data_source.records.get(row_number=9)
    record.data["Имя"] = "1234.5"
    record.save()
    edit_url = reverse("mapping:edit", args=[mapping.pk])
    data = {
        "template": mapping.template_id,
        "data_source": mapping.data_source_id,
        "name": mapping.name,
        "col_name": "Имя",
        "fmt_name": "decimal",
        "req_name": "on",
    }
    assert client.post(edit_url, data).status_code == 302
    assert 'value="decimal" selected' in client.get(edit_url).content.decode()
    page = client.get(reverse("generation:wizard"), {"mapping_id": mapping.pk})
    fields = {
        "mapping_id": mapping.pk,
        "draft": page.context["draft_id"],
        "page_token": page.context["page_token"],
        "record_ids": [record.pk],
        "include_samples": "1",
    }
    preflight = reverse("generation:wizard_preflight")
    cards = client.post(preflight, fields).json()["samples_html"]
    assert "1234,50" in cards and "Испытуемый" not in cards
    trial = reverse("generation:wizard_trial")
    assert client.post(trial, {**fields, "trial_id": record.pk + 1}).status_code == 400
    result = client.post(trial, {**fields, "trial_id": record.pk})
    assert result.status_code == 200
    doc = Document(io.BytesIO(b"".join(result.streaming_content)))
    assert doc.paragraphs[0].text == "Запись 1234,50"
    assert not GenerationBatch.objects.exists()
    fields["record_ids"] = [mapping.data_source.records.get(row_number=1).pk]
    assert client.post(preflight, fields).json()["invalid_count"] == 1
    post_selection(client, page, action="launch", checked_rows=[record.pk], follow=False)
    batch = GenerationBatch.objects.get(mapping_config=mapping)
    with batch.documents.get().file.open("rb") as stream:
        assert Document(stream).paragraphs[0].text == doc.paragraphs[0].text
