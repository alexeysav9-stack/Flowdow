"""Tests for accepting and executing the confirmed generation inputs."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import connection, connections, transaction
from django.test import Client
from django.urls import reverse

from apps.accounts.models import UserRole
from apps.data_sources.services import DataSourceService
from apps.generation.async_services import BatchLaunchService
from apps.generation.models import BatchStatus, GenerationBatch
from apps.generation.services import DocumentGenerationService
from apps.mapping.services import MappingService
from apps.templates_manager.models import TemplateStatus
from apps.templates_manager.services import TemplateService
from tests.conftest import make_docx_bytes, make_uploaded_csv, make_uploaded_docx
from tests.test_generation.test_stabilization import (
    EXPECTED_TEXTS,
    _downloaded_texts,
    _launch_selected,
    _paused_worker,
    _select_rows,
)
from tests.test_generation.test_wizard_selection import create_mapping, post_selection

pytestmark = pytest.mark.django_db(transaction=True)

GROUP_TEXTS = ["Запись Участники", "Запись Участники"]


@pytest.fixture(autouse=True)
def _background_generation(settings, tmp_path):
    settings.FLOWDOW_GENERATION_EAGER = False
    settings.MEDIA_ROOT = str(tmp_path / "media")


def _replace_rules(mapping, user, rules, *, template=None):
    return MappingService.create_or_update_mapping_config(
        name=mapping.name,
        template=template or mapping.template,
        data_source=mapping.data_source,
        rules_data=[{"template_variable": variable, **rule} for variable, rule in rules.items()],
        user=user,
        config_id=mapping.pk,
    )


def _select_group_column(mapping, user, *, template=None):
    return _replace_rules(
        mapping,
        user,
        {"name": {"source_column": "Группа", "default_value": "Без группы", "required": False}},
        template=template,
    )


def _run_selected(client, mapping, page, monkeypatch):
    with _paused_worker(monkeypatch) as entered:
        batch = _launch_selected(client, mapping, page)
        assert entered.wait(timeout=10), "The generation worker did not reach the pause"
    batch.refresh_from_db()
    return batch


def _submit_confirmation(client, page, *, token=None, follow=True):
    return post_selection(
        client,
        page,
        action="launch",
        intent_token=page.context["intent_token"] if token is None else token,
        follow=follow,
    )


def _assert_original_selection(page, original_page, record_ids):
    assert page.status_code == 200
    assert page.resolver_match.view_name == "generation:wizard"
    assert page.context["draft_id"] == original_page.context["draft_id"]
    assert page.context["selected_ids"] == record_ids
    assert page.context["intent_token"] != original_page.context["intent_token"]


def _assert_no_documents(batch):
    batch.refresh_from_db()
    assert batch.status == BatchStatus.FAILED
    assert batch.successful_records == 0
    assert not batch.output_file
    assert all(not document.file for document in batch.documents.all())
    assert batch.error_message


def _assert_document_links(batch, mapping):
    expected_ids = list(
        mapping.data_source.records.order_by("row_number").values_list("pk", flat=True)
    )
    entries = list(batch.records.order_by("position"))
    assert [entry.row_number for entry in entries] == [1, 2]
    assert [entry.original_record_id for entry in entries] == expected_ids
    assert [entry.data_record_id for entry in entries] == expected_ids
    assert entries[0].position < entries[1].position
    assert set(batch.documents.values_list("data_record_id", "batch_record_id")) == {
        (entry.data_record_id, entry.pk) for entry in entries
    }


def test_changed_rules_require_a_new_confirmation_and_preserve_the_draft(
    client, admin_user, monkeypatch
):
    mapping = create_mapping(admin_user, row_count=2)
    client.force_login(admin_user)
    page, record_ids = _select_rows(client, mapping)
    mapping = _select_group_column(mapping, admin_user)

    with _paused_worker(monkeypatch):
        refreshed = _submit_confirmation(client, page)
    assert not GenerationBatch.objects.exists()
    _assert_original_selection(refreshed, page, record_ids)
    assert refreshed.context["preflight"].valid_count == 2

    batch = _run_selected(client, mapping, refreshed, monkeypatch)
    assert batch.status == BatchStatus.COMPLETED
    assert batch.config_snapshot["rules"] == mapping.get_rules_dict()
    _assert_document_links(batch, mapping)
    assert _downloaded_texts(client, batch) == GROUP_TEXTS


@pytest.mark.parametrize("mismatch", ["other_draft", "previous_revision"])
def test_confirmation_cannot_be_reused_with_a_different_draft_or_revision(
    client, admin_user, settings, mismatch
):
    settings.FLOWDOW_GENERATION_EAGER = True
    mapping = create_mapping(admin_user, row_count=2)
    client.force_login(admin_user)
    page, record_ids = _select_rows(client, mapping)
    if mismatch == "other_draft":
        foreign_page, _ = _select_rows(client, mapping)
        assert foreign_page.context["draft_id"] != page.context["draft_id"]
    else:
        foreign_page = page
        page = post_selection(client, page, action="save")
        assert foreign_page.context["page_token"] != page.context["page_token"]

    refreshed = _submit_confirmation(client, page, token=foreign_page.context["intent_token"])
    assert not GenerationBatch.objects.exists()
    _assert_original_selection(refreshed, page, record_ids)


@pytest.mark.parametrize("changed_input", ["template_file", "first_cell"])
def test_worker_stops_when_confirmed_content_changes_in_place(
    client, admin_user, monkeypatch, changed_input
):
    mapping = create_mapping(admin_user, row_count=2)
    client.force_login(admin_user)
    page, _ = _select_rows(client, mapping)

    with _paused_worker(monkeypatch) as entered:
        batch = _launch_selected(client, mapping, page)
        assert entered.wait(timeout=10), "The generation worker did not reach the pause"
        if changed_input == "template_file":
            field = mapping.template.file
            with field.storage.open(field.name, "wb") as target:
                target.write(make_docx_bytes(["Подменённый шаблон {{ name }}"]))
        else:
            record = mapping.data_source.records.get(row_number=1)
            record.data["Имя"] = "Подменённое имя"
            record.save(update_fields=["data"])

    _assert_no_documents(batch)
    reason = batch.error_message.casefold()
    assert ("шаблон" if changed_input == "template_file" else "строк") in reason


@pytest.mark.parametrize("change", ["disable", "delete"])
def test_worker_fails_if_the_original_initiator_is_unavailable(
    client, standard_user, monkeypatch, change
):
    mapping = create_mapping(standard_user, row_count=2)
    client.force_login(standard_user)
    page, _ = _select_rows(client, mapping)

    with _paused_worker(monkeypatch) as entered:
        batch = _launch_selected(client, mapping, page)
        assert entered.wait(timeout=10), "The generation worker did not reach the pause"
        if change == "delete":
            standard_user.delete()
        else:
            standard_user.is_active = False
            standard_user.save(update_fields=["is_active"])

    _assert_no_documents(batch)
    assert any(
        word in batch.error_message.casefold() for word in ("инициатор", "пользовател", "прав")
    )


def test_activating_and_migrating_mapping_preserves_the_confirmed_template_version(
    client, admin_user, monkeypatch
):
    mapping = create_mapping(admin_user, row_count=2)
    version_one = mapping.template
    old_rules = mapping.get_rules_dict()
    version_two = TemplateService.create_template_version(
        version_one.document_type,
        make_uploaded_docx("version_two.docx", ["Версия 2 {{ name }}"]),
        status=TemplateStatus.DRAFT,
        user=admin_user,
    )
    client.force_login(admin_user)
    page, _ = _select_rows(client, mapping)

    with _paused_worker(monkeypatch) as entered:
        first = _launch_selected(client, mapping, page)
        assert entered.wait(timeout=10), "The generation worker did not reach the pause"
        TemplateService.activate_template(
            version_two, user=admin_user, expected_active_id=version_one.pk
        )
        mapping = _select_group_column(mapping, admin_user, template=version_two)

    first.refresh_from_db()
    version_one.refresh_from_db()
    assert version_one.status == TemplateStatus.ARCHIVED
    assert first.status == BatchStatus.COMPLETED
    assert first.template_id == version_one.pk
    assert first.config_snapshot["template_version"] == version_one.version
    assert first.config_snapshot["rules"] == old_rules
    _assert_document_links(first, mapping)
    assert _downloaded_texts(client, first) == EXPECTED_TEXTS

    page, _ = _select_rows(client, mapping)
    second = _run_selected(client, mapping, page, monkeypatch)
    assert second.status == BatchStatus.COMPLETED
    assert second.template_id == version_two.pk
    assert second.config_snapshot["template_version"] == version_two.version
    assert second.config_snapshot["rules"] == mapping.get_rules_dict()
    assert _downloaded_texts(client, second) == ["Версия 2 Участники", "Версия 2 Участники"]

    history = client.get(reverse("generation:history"))
    assert history.status_code == 200
    assert {batch.pk: batch.template_version for batch in history.context["batches"]} == {
        first.pk: version_one.version,
        second.pk: version_two.version,
    }


def test_archiving_a_template_allows_the_accepted_batch_and_blocks_a_new_launch(
    client, admin_user, monkeypatch, settings
):
    mapping = create_mapping(admin_user, row_count=2)
    client.force_login(admin_user)
    accepted_page, _ = _select_rows(client, mapping)
    separate_page, record_ids = _select_rows(client, mapping)

    with _paused_worker(monkeypatch) as entered:
        batch = _launch_selected(client, mapping, accepted_page)
        assert entered.wait(timeout=10), "The generation worker did not reach the pause"
        TemplateService.archive_template(mapping.template, user=admin_user)

    batch.refresh_from_db()
    assert batch.status == BatchStatus.COMPLETED
    assert _downloaded_texts(client, batch) == EXPECTED_TEXTS

    settings.FLOWDOW_GENERATION_EAGER = True
    rejected = _submit_confirmation(client, separate_page)
    assert GenerationBatch.objects.count() == 1
    _assert_original_selection(rejected, separate_page, record_ids)
    assert rejected.context["is_valid"] is False


def test_retry_confirms_current_rules_and_leaves_the_original_documents(
    client, admin_user, monkeypatch
):
    mapping = create_mapping(admin_user, row_count=2)
    client.force_login(admin_user)
    page, record_ids = _select_rows(client, mapping)
    original = _run_selected(client, mapping, page, monkeypatch)
    assert original.status == BatchStatus.COMPLETED

    mapping = _select_group_column(mapping, admin_user)
    new_session = Client()
    new_session.force_login(admin_user)
    restored = new_session.post(
        reverse("generation:restore", args=[original.pk]), {"mode": "all"}, follow=True
    )
    assert restored.context["selected_ids"] == record_ids
    assert GenerationBatch.objects.count() == 1

    repeated = _run_selected(new_session, mapping, restored, monkeypatch)
    assert repeated.status == BatchStatus.COMPLETED
    assert repeated.pk != original.pk
    assert repeated.config_snapshot["rules"] == mapping.get_rules_dict()
    assert _downloaded_texts(new_session, repeated) == GROUP_TEXTS
    assert _downloaded_texts(new_session, original) == EXPECTED_TEXTS


def test_concurrent_mapping_edit_and_confirmation_do_not_mix_rule_versions(
    client, admin_user, settings
):
    settings.FLOWDOW_GENERATION_EAGER = True
    mapping = create_mapping(admin_user, row_count=2)
    template = TemplateService.create_template_version(
        mapping.template.document_type,
        make_uploaded_docx("two_fields.docx", ["{{ name }} / {{ group }}"]),
        user=admin_user,
    )
    mapping = _replace_rules(
        mapping,
        admin_user,
        {
            "name": {"source_column": "Имя", "default_value": "Старое имя", "required": True},
            "group": {
                "source_column": "Группа",
                "default_value": "Старая группа",
                "required": False,
            },
        },
        template=template,
    )
    client.force_login(admin_user)
    page, record_ids = _select_rows(client, mapping)
    new_rules = {
        "name": {"source_column": "Группа", "default_value": "Новая группа", "required": False},
        "group": {"source_column": "Имя", "default_value": "Новое имя", "required": True},
    }
    edit_pending, release_edit, acceptance_reached_lock = Event(), Event(), Event()

    def edit_mapping():
        try:
            with transaction.atomic():
                _replace_rules(mapping, admin_user, new_rules)
                edit_pending.set()
                assert release_edit.wait(timeout=15), "The mapping edit was not released"
        finally:
            connections.close_all()

    def observe_acceptance_lock(execute, sql, params, many, context):
        statement = sql.lstrip().upper()
        if statement.startswith("BEGIN IMMEDIATE") or "FOR UPDATE" in statement:
            acceptance_reached_lock.set()
        return execute(sql, params, many, context)

    def confirm():
        try:
            with connection.execute_wrapper(observe_acceptance_lock):
                return _submit_confirmation(client, page)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as executor:
        edit = executor.submit(edit_mapping)
        try:
            assert edit_pending.wait(timeout=10), "The mapping edit did not reach its commit point"
            confirmation = executor.submit(confirm)
            assert acceptance_reached_lock.wait(timeout=10), "Confirmation did not attempt its lock"
        finally:
            release_edit.set()
        edit.result(timeout=20)
        refreshed = confirmation.result(timeout=20)

    assert not GenerationBatch.objects.exists()
    _assert_original_selection(refreshed, page, record_ids)
    batch = _launch_selected(client, mapping, refreshed)
    assert batch.status == BatchStatus.COMPLETED
    assert batch.config_snapshot["rules"] == new_rules
    assert _downloaded_texts(client, batch) == [
        "Участники / Испытуемый 001",
        "Участники / Испытуемый 002",
    ]


@pytest.mark.parametrize("change", ["disable", "demote"])
def test_direct_calls_reject_stale_disabled_user_object(standard_user, settings, change):
    settings.FLOWDOW_GENERATION_EAGER = True
    mapping = create_mapping(standard_user, row_count=2)
    records = list(mapping.data_source.records.order_by("row_number"))
    stale_user = get_user_model().objects.get(pk=standard_user.pk)
    assert stale_user.is_active is True

    if change == "disable":
        get_user_model().objects.filter(pk=standard_user.pk).update(is_active=False)
    else:
        get_user_model().objects.filter(pk=standard_user.pk).update(role=UserRole.VIEWER)

    with pytest.raises(PermissionDenied):
        DocumentGenerationService.generate_batch(mapping, records, user=stale_user)

    with pytest.raises(PermissionDenied):
        BatchLaunchService.launch_with_intent(
            mapping_config=mapping,
            data_records=records,
            user=stale_user,
        )

    assert not GenerationBatch.objects.exists()


def test_legacy_post_rejects_incomplete_record_ids_without_truncating(client, admin_user, settings):
    settings.FLOWDOW_GENERATION_EAGER = True
    mapping = create_mapping(admin_user, row_count=3)
    foreign_source = DataSourceService.create_data_source(
        name="Сторонняя таблица",
        uploaded_file=make_uploaded_csv("foreign.csv", [["Имя"], ["Чужой 1"]]),
        user=admin_user,
    )
    foreign_id = foreign_source.records.values_list("pk", flat=True).get()
    ids = list(mapping.data_source.records.order_by("row_number").values_list("pk", flat=True))
    deleted_id = ids[2]
    mapping.data_source.records.filter(pk=deleted_id).delete()

    client.force_login(admin_user)
    wizard_url = reverse("generation:wizard")
    for bad_ids in (
        [ids[0], deleted_id],
        [ids[0], foreign_id],
        [ids[0], ids[0]],
        [ids[0], "invalid"],
    ):
        response = client.post(
            wizard_url,
            {"mapping_id": mapping.pk, "record_ids": [str(item) for item in bad_ids]},
            follow=True,
        )
        assert response.status_code == 200
        assert not GenerationBatch.objects.exists()

    ok_response = client.post(
        wizard_url,
        {"mapping_id": mapping.pk, "record_ids": [str(ids[0]), str(ids[1])]},
        follow=False,
    )
    assert ok_response.status_code == 302
    batch = GenerationBatch.objects.get()
    assert batch.total_records == batch.successful_records == 2


def test_worker_reads_501_plus_rows_during_active_heartbeat(
    client, admin_user, settings, monkeypatch
):
    settings.FLOWDOW_GENERATION_EAGER = False
    settings.FLOWDOW_GENERATION_LEASE_SECONDS = 0.6
    settings.FLOWDOW_GENERATION_HEARTBEAT_SECONDS = 0.02
    mapping = create_mapping(admin_user, row_count=505)
    render_one = DocumentGenerationService.generate_single_document

    def slow_boundary_render(*args, **kwargs):
        row = kwargs.get("data_record")
        if row is not None and row.row_number in (1, 501):
            Event().wait(0.08)
        return render_one(*args, **kwargs)

    monkeypatch.setattr(DocumentGenerationService, "generate_single_document", slow_boundary_render)

    client.force_login(admin_user)
    page = client.get(reverse("generation:wizard"), {"mapping_id": mapping.pk})
    selected = post_selection(client, page, action="select_all")
    assert selected.context["selected_count"] == 505

    batch = _launch_selected(client, mapping, selected)
    BatchLaunchService.wait_for_batch(batch.pk, timeout=60)
    batch.refresh_from_db()
    assert batch.status == BatchStatus.COMPLETED
    assert batch.total_records == 505
    assert batch.successful_records == 505
    assert batch.failed_records == 0
    assert batch.documents.count() == 505
    assert batch.heartbeat_at is not None and batch.started_at is not None
    assert batch.heartbeat_at > batch.started_at
