"""Exercise generation leases with independent Django processes."""

import multiprocessing
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from multiprocessing.connection import Connection
from multiprocessing.process import BaseProcess
from multiprocessing.synchronize import Barrier, Event
from time import sleep
from typing import Any

import django
import pytest
from django.conf import settings as django_settings
from django.db import connection, connections
from django.urls import reverse
from django.utils import timezone

pytestmark = pytest.mark.django_db(transaction=True)

PROCESS_TIMEOUT = 30
WORKER_TIMEOUT = 60
SPAWN = multiprocessing.get_context("spawn")


@pytest.fixture
def process_settings(settings, tmp_path) -> dict[str, Any]:
    settings.FLOWDOW_GENERATION_EAGER = False
    settings.FLOWDOW_GENERATION_LEASE_SECONDS = 2.0
    settings.FLOWDOW_GENERATION_HEARTBEAT_SECONDS = 0.1
    settings.MEDIA_ROOT = str(tmp_path / "media")
    return {
        "DATABASES": {"default": connection.settings_dict.copy()},
        "FLOWDOW_GENERATION_EAGER": settings.FLOWDOW_GENERATION_EAGER,
        "FLOWDOW_GENERATION_LEASE_SECONDS": settings.FLOWDOW_GENERATION_LEASE_SECONDS,
        "FLOWDOW_GENERATION_HEARTBEAT_SECONDS": settings.FLOWDOW_GENERATION_HEARTBEAT_SECONDS,
        "MEDIA_ROOT": settings.MEDIA_ROOT,
        "ALLOWED_HOSTS": [*settings.ALLOWED_HOSTS, "testserver"],
    }


@contextmanager
def _child_process(
    target: Callable[..., None], *args: Any
) -> Iterator[tuple[BaseProcess, Connection]]:
    reader, writer = SPAWN.Pipe(duplex=False)
    process = SPAWN.Process(target=target, args=(writer, *args))
    with reader, writer:
        process.start()
        writer.close()
        try:
            yield process, reader
        finally:
            if process.is_alive():
                process.kill()
            process.join(timeout=PROCESS_TIMEOUT)
            assert not process.is_alive(), f"{target.__name__} did not exit"
            process.close()


def _receive(reader: Connection) -> Any:
    assert reader.poll(PROCESS_TIMEOUT), "Child process did not send a result"
    try:
        return reader.recv()
    except EOFError as exc:
        raise AssertionError("Child process exited without sending a result") from exc


def _assert_success(process: BaseProcess) -> None:
    process.join(timeout=PROCESS_TIMEOUT)
    assert process.exitcode == 0, f"{process.name} exited with {process.exitcode}"


@contextmanager
def _django_process(config: dict[str, Any]) -> Iterator[None]:
    for name, value in config.items():
        setattr(django_settings, name, value)
    django.setup()
    try:
        yield
    finally:
        connections.close_all()


def _launch_paused(
    writer: Connection, config: dict[str, Any], user_id: int, mapping_id: int, release: Event
) -> None:
    with writer, _django_process(config):
        from django.contrib.auth import get_user_model

        from apps.generation.async_services import BatchLaunchService
        from apps.mapping.models import MappingConfig

        def pause_after_claim(batch_id: int) -> None:
            writer.send(batch_id)
            if not release.wait(timeout=WORKER_TIMEOUT):
                raise TimeoutError(f"Batch {batch_id} was never released")

        BatchLaunchService._before_worker_execute = staticmethod(pause_after_claim)
        mapping = MappingConfig.objects.get(pk=mapping_id)
        result = BatchLaunchService.launch_with_intent(
            mapping_config=mapping,
            data_records=mapping.data_source.records.order_by("row_number"),
            user=get_user_model().objects.get(pk=user_id),
        )
        assert result.created
        BatchLaunchService.wait_for_batch(result.batch.pk, timeout=WORKER_TIMEOUT)


def _open_generation_pages(
    writer: Connection, config: dict[str, Any], user_id: int, batch_id: int
) -> None:
    with writer, _django_process(config):
        from django.contrib.auth import get_user_model
        from django.test import Client

        from apps.generation.models import GenerationBatch

        client = Client()
        client.force_login(get_user_model().objects.get(pk=user_id))
        routes = ("core:dashboard", "generation:history", "generation:status")
        observations = {}
        for route in routes:
            args = [batch_id] if route == "generation:status" else []
            response = client.get(reverse(route, args=args))
            observations[route] = (
                response.status_code,
                GenerationBatch.objects.get(pk=batch_id).status,
            )
        writer.send((observations, response.json()))


def _recover(writer: Connection, config: dict[str, Any], start: Barrier) -> None:
    with writer, _django_process(config):
        from apps.generation.async_services import BatchLaunchService

        start.wait(timeout=PROCESS_TIMEOUT)
        writer.send(BatchLaunchService.recover_stale_batches())


def test_generation_pages_in_another_process_preserve_a_live_batch(
    client, admin_user, process_settings
):
    from apps.audit.models import AuditLog
    from apps.generation.models import BatchStatus, GenerationBatch
    from tests.test_generation.test_stabilization import EXPECTED_TEXTS, _downloaded_texts
    from tests.test_generation.test_wizard_selection import create_mapping

    mapping = create_mapping(admin_user, row_count=2)
    release = SPAWN.Event()
    with _child_process(_launch_paused, process_settings, admin_user.pk, mapping.pk, release) as (
        owner,
        ready,
    ):
        batch_id = _receive(ready)
        batch = GenerationBatch.objects.get(pk=batch_id)
        assert batch.status == BatchStatus.PROCESSING
        assert batch.attempt_id and batch.lease_owner

        with _child_process(_open_generation_pages, process_settings, admin_user.pk, batch_id) as (
            observer,
            result,
        ):
            assert observer.pid != owner.pid
            observations, status = _receive(result)
            _assert_success(observer)

        assert observations == {
            "core:dashboard": (200, BatchStatus.PROCESSING),
            "generation:history": (200, BatchStatus.PROCESSING),
            "generation:status": (200, BatchStatus.PROCESSING),
        }
        assert status["id"] == batch_id
        assert status["status"] == BatchStatus.PROCESSING
        assert status["is_terminal"] is False
        assert owner.is_alive()
        assert not AuditLog.objects.filter(action="GENERATION_BATCH_INTERRUPTED").exists()
        release.set()
        _assert_success(owner)

    batch.refresh_from_db()
    assert batch.status == BatchStatus.COMPLETED
    assert GenerationBatch.objects.count() == 1
    client.force_login(admin_user)
    assert _downloaded_texts(client, batch) == EXPECTED_TEXTS


def test_concurrent_recovery_interrupts_a_killed_workers_batch_once(
    client, admin_user, process_settings
):
    from django.contrib.messages import get_messages

    from apps.audit.models import AuditLog
    from apps.generation.async_services import BatchLaunchService
    from apps.generation.models import BatchStatus, GenerationBatch
    from tests.test_generation.test_wizard_selection import create_mapping

    mapping = create_mapping(admin_user, row_count=2)
    record_ids = list(
        mapping.data_source.records.order_by("row_number").values_list("pk", flat=True)
    )
    release = SPAWN.Event()
    with _child_process(_launch_paused, process_settings, admin_user.pk, mapping.pk, release) as (
        owner,
        ready,
    ):
        batch = GenerationBatch.objects.get(pk=_receive(ready))
        assert batch.status == BatchStatus.PROCESSING
        assert batch.lease_expires_at > timezone.now()
        assert list(batch.records.values_list("original_record_id", flat=True)) == record_ids
        owner.kill()
        owner.join(timeout=PROCESS_TIMEOUT)
        assert owner.exitcode not in (None, 0)

    batch.refresh_from_db()
    assert batch.status == BatchStatus.PROCESSING
    start = SPAWN.Barrier(3)
    with (
        _child_process(_recover, process_settings, start) as (first, first_result),
        _child_process(_recover, process_settings, start) as (second, second_result),
    ):
        # The owner is gone and cannot renew its last committed lease.
        remaining = (batch.lease_expires_at - timezone.now()).total_seconds()
        if remaining > 0:
            sleep(remaining)
        assert batch.lease_expires_at <= timezone.now()
        start.wait(timeout=PROCESS_TIMEOUT)
        assert sorted((_receive(first_result), _receive(second_result))) == [0, 1]
        _assert_success(first)
        _assert_success(second)

    batch.refresh_from_db()
    assert batch.status == BatchStatus.FAILED
    assert batch.finished_at is not None
    assert batch.error_message
    assert batch.processed_records == 0
    assert not batch.documents.exists()
    assert list(batch.records.values_list("original_record_id", flat=True)) == record_ids
    assert BatchLaunchService.recover_stale_batches() == 0
    event = AuditLog.objects.get(action="GENERATION_BATCH_INTERRUPTED")
    assert (event.resource_type, event.resource_id) == ("GenerationBatch", str(batch.pk))

    client.force_login(admin_user)
    status = client.get(reverse("generation:status", args=[batch.pk])).json()
    assert status["status"] == BatchStatus.FAILED
    assert status["is_terminal"] is True
    assert status["error_message"] == batch.error_message
    restored = client.post(
        reverse("generation:restore", args=[batch.pk]), {"mode": "all"}, follow=True
    )
    assert restored.status_code == 200
    assert restored.resolver_match.view_name == "generation:wizard", [
        str(message) for message in get_messages(restored.wsgi_request)
    ]
    assert restored.context["selected_ids"] == set(record_ids)
