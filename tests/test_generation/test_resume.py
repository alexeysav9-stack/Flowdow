"""Regression tests for returning to an interrupted batch's original selection."""

import pytest
from django.contrib.messages import get_messages
from django.test import Client
from django.urls import reverse

from apps.data_sources.services import DataSourceService
from apps.generation.async_services import BatchLaunchService
from apps.generation.models import (
    BatchStatus,
    GeneratedDocument,
    GenerationBatch,
    GenerationDocumentStatus,
)
from apps.generation.services import DocumentGenerationService, GenerationValidationError
from tests.conftest import make_uploaded_csv
from tests.test_generation.test_stabilization import (
    _downloaded_texts,
    _launch_selected,
    _select_rows,
)
from tests.test_generation.test_wizard_selection import create_mapping, post_selection

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def _isolate_generation(settings, tmp_path):
    settings.FLOWDOW_GENERATION_EAGER = False
    settings.FLOWDOW_ENABLE_WEB_SETUP = False
    settings.MEDIA_ROOT = str(tmp_path / "media")


def _fail_before_first_result(client, mapping, page, monkeypatch):
    def stop_worker(_batch_id):
        raise GenerationValidationError("Контрольный сбой до первой записи результата")

    with monkeypatch.context() as patch:
        patch.setattr(BatchLaunchService, "_before_worker_execute", staticmethod(stop_worker))
        batch = _launch_selected(client, mapping, page)
        BatchLaunchService.wait_for_batch(batch.pk)

    batch.refresh_from_db()
    assert batch.status == BatchStatus.FAILED
    assert batch.error_message == "Контрольный сбой до первой записи результата"
    assert not batch.documents.exists()
    return batch


def _restore(client, batch, mode):
    response = client.post(
        reverse("generation:restore", args=[batch.pk]), {"mode": mode}, follow=True
    )
    assert response.status_code == 200
    assert response.resolver_match.view_name == "generation:wizard", [
        str(message) for message in get_messages(response.wsgi_request)
    ]
    return response


@pytest.fixture
def interrupted_batch(client, standard_user, monkeypatch):
    mapping = create_mapping(standard_user, row_count=5)
    records = {row.row_number: row for row in mapping.data_source.records.all()}
    records[3].data["Имя"] = ""
    records[3].save(update_fields=["data"])
    client.force_login(standard_user)
    page = client.get(reverse("generation:wizard"), {"mapping_id": mapping.pk})
    selected = post_selection(
        client, page, action="save", checked_rows=[row.pk for row in records.values()]
    )
    render_one = DocumentGenerationService.generate_single_document

    def interrupt_after_first_chunk(**kwargs):
        if kwargs["data_record"].row_number == 4:
            raise GenerationValidationError("Контрольное прерывание после записи первой порции")
        return render_one(**kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(DocumentGenerationService, "GENERATED_DOCS_BULK_CHUNK_SIZE", 3)
        patch.setattr(
            DocumentGenerationService,
            "generate_single_document",
            staticmethod(interrupt_after_first_chunk),
        )
        response = post_selection(
            client,
            selected,
            action="launch",
            intent_token=selected.context["intent_token"],
            confirm_partial="1",
            follow=False,
        )
        batch = GenerationBatch.objects.get()
        BatchLaunchService.wait_for_batch(batch.pk)

    batch.refresh_from_db()
    assert response.url == reverse("generation:detail", args=[batch.pk])
    assert batch.status == BatchStatus.FAILED
    assert batch.error_message == "Контрольное прерывание после записи первой порции"
    assert (batch.successful_records, batch.failed_records, batch.unprocessed_records) == (2, 1, 2)
    assert list(batch.documents.values_list("batch_record__row_number", "status")) == [
        (1, GenerationDocumentStatus.SUCCESS),
        (2, GenerationDocumentStatus.SUCCESS),
        (3, GenerationDocumentStatus.FAILED),
    ]
    return batch, records


def test_remaining_retry_excludes_successful_documents(client, interrupted_batch):
    batch, records = interrupted_batch
    failed = _restore(client, batch, "failed")
    assert failed.context["selected_ids"] == {records[3].pk}

    remaining = _restore(client, batch, "remaining")
    expected_ids = {records[number].pk for number in (3, 4, 5)}
    assert remaining.context["selected_ids"] == expected_ids
    assert remaining.context["preflight"].invalid_count == 1
    assert GenerationBatch.objects.count() == 1

    records[3].data["Имя"] = "Испытуемый 003"
    records[3].save(update_fields=["data"])
    remaining = _restore(client, batch, "remaining")
    retry = _launch_selected(client, batch.mapping_config, remaining)
    BatchLaunchService.wait_for_batch(retry.pk)
    retry.refresh_from_db()
    assert retry.status == BatchStatus.COMPLETED
    assert retry.successful_records == 3
    assert set(retry.documents.values_list("data_record_id", flat=True)) == expected_ids
    assert batch.documents.filter(status=GenerationDocumentStatus.SUCCESS).count() == 2


def test_unprocessed_filter_applies_before_pagination(client, interrupted_batch):
    batch, _ = interrupted_batch
    detail = reverse("generation:detail", args=[batch.pk])
    for page_number, row_number in ((1, 4), (2, 5)):
        response = client.get(
            detail, {"doc_status": "unprocessed", "page_size": 1, "page": page_number}
        )
        assert response.status_code == 200
        page = response.context["page_obj"]
        assert (page.number, page.paginator.count, page.paginator.num_pages) == (page_number, 2, 2)
        assert [row.row_number for row in page.object_list] == [row_number]


def test_early_failure_restores_rows_101_and_150_in_new_session(
    client, standard_user, monkeypatch, settings
):
    mapping = create_mapping(standard_user, row_count=150)
    ids = dict(mapping.data_source.records.values_list("row_number", "pk"))
    client.force_login(standard_user)
    page = client.get(reverse("generation:wizard"), {"mapping_id": mapping.pk})
    page = post_selection(client, page, target_page=5)
    page = post_selection(client, page, target_page=6, checked_rows=[ids[101]])
    page = post_selection(
        client, page, action="search", search="ИСПЫТУЕМЫЙ 150", checked_rows=[ids[150]]
    )
    batch = _fail_before_first_result(client, mapping, page, monkeypatch)

    new_session = Client(enforce_csrf_checks=True)
    new_session.force_login(standard_user)
    history = new_session.get(reverse("generation:history"))
    assert history.status_code == 200
    assert [item.pk for item in history.context["batches"]] == [batch.pk]
    restore_url = reverse("generation:restore", args=[batch.pk])
    assert new_session.get(restore_url).status_code == 405
    assert new_session.post(restore_url, {"mode": "all"}).status_code == 403
    new_session.defaults["HTTP_X_CSRFTOKEN"] = new_session.cookies[settings.CSRF_COOKIE_NAME].value
    restored = _restore(new_session, batch, "all")
    assert restored.context["selected_ids"] == {ids[101], ids[150]}
    assert not batch.documents.exists()
    assert GenerationBatch.objects.count() == 1

    page = post_selection(new_session, restored, target_page=5)
    assert page.context["selected_on_page"] == 1
    page = post_selection(new_session, page, action="search", search="испЫТУЕМЫЙ 150")
    assert [row.row_number for row in page.context["records"]] == [150]
    assert page.context["selected_ids"] == {ids[101], ids[150]}
    assert page.context["hidden_by_filter_count"] == 1

    retry = _launch_selected(new_session, mapping, page)
    BatchLaunchService.wait_for_batch(retry.pk)
    assert _downloaded_texts(new_session, retry) == [
        "Запись Испытуемый 101",
        "Запись Испытуемый 150",
    ]


@pytest.mark.parametrize(
    ("mode", "restored_rows", "requested"), [("all", (2, 4), 5), ("remaining", (4,), 4)]
)
def test_legacy_partial_batch_reports_unknown_rows(
    client, standard_user, mode, restored_rows, requested
):
    mapping = create_mapping(standard_user, row_count=5)
    ids = dict(mapping.data_source.records.values_list("row_number", "pk"))
    batch = GenerationBatch.objects.create(
        mapping_config=mapping,
        template=mapping.template,
        data_source=mapping.data_source,
        initiated_by=standard_user,
        status=BatchStatus.FAILED,
        total_records=5,
        processed_records=2,
        successful_records=1,
        failed_records=1,
    )
    GeneratedDocument.objects.bulk_create(
        [
            GeneratedDocument(
                batch=batch, data_record_id=ids[2], status=GenerationDocumentStatus.SUCCESS
            ),
            GeneratedDocument(
                batch=batch, data_record_id=ids[4], status=GenerationDocumentStatus.FAILED
            ),
        ]
    )
    client.force_login(standard_user)

    response = _restore(client, batch, mode)
    assert response.context["selected_ids"] == {ids[number] for number in restored_rows}
    restoration = response.context["restore_context"]
    assert restoration["requested_count"] == requested
    assert restoration["missing_count"] == 3
    assert f"восстановлено {len(restored_rows)} из {requested}" in response.content.decode()


def test_restore_ignores_reimport_and_denies_other_operator_without_document_results(
    client, standard_user, other_operator_user, monkeypatch
):
    mapping = create_mapping(standard_user, row_count=2)
    client.force_login(standard_user)
    page, ids = _select_rows(client, mapping)
    batch = _fail_before_first_result(client, mapping, page, monkeypatch)

    original = mapping.data_source.records.get(row_number=2)
    deleted_id = original.pk
    original.delete()
    replacement = DataSourceService.create_data_source(
        name=mapping.data_source.name,
        uploaded_file=make_uploaded_csv(
            "reimport.csv", [["Имя"], ["Испытуемый 001"], ["Испытуемый 002"]]
        ),
        user=standard_user,
    )
    assert replacement.records.filter(row_number=2).exists()

    restored = _restore(client, batch, "all")
    assert restored.context["selected_ids"] == ids - {deleted_id}
    assert restored.context["restore_context"]["missing_count"] == 1
    assert "восстановлено 1 из 2" in restored.content.decode()

    client.force_login(other_operator_user)
    assert client.get(reverse("generation:detail", args=[batch.pk])).status_code == 403
    assert (
        client.post(reverse("generation:restore", args=[batch.pk]), {"mode": "all"}).status_code
        == 403
    )
