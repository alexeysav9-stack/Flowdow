"""Architectural tests verifying storage abstraction, env/workspace separation, and audit logging."""

import io
import json
import logging
import zipfile

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.test import RequestFactory, override_settings
from django.urls import reverse
from docx import Document

from apps.accounts.models import UserRole
from apps.accounts.services import UserService
from apps.audit.models import AuditLog
from apps.audit.services import AuditService
from apps.core.logging import JsonLogFormatter, get_client_ip
from apps.core.storage import delete_storage_file, get_storage_ref
from apps.data_sources.models import DataSource
from apps.data_sources.services import DataSourceService, DataSourceValidationError
from apps.documents.models import DocumentType
from apps.generation.models import BatchStatus, GenerationBatch
from apps.generation.services import DocumentGenerationService
from apps.mapping.services import MappingService, MappingValidationService, get_system_variables
from apps.organizations.models import Organization, OrganizationSettings
from apps.organizations.services import OrganizationService
from apps.templates_manager.models import Template
from apps.templates_manager.services import TemplateService
from tests.conftest import make_uploaded_csv, make_uploaded_docx, make_uploaded_xlsx


class _RemoteOnlyMemoryStorage(Storage):
    """Simulates cloud/S3 storage where .path() is unsupported (raises NotImplementedError)."""

    def __init__(self, *, non_seekable: bool = False) -> None:
        self._objects: dict[str, bytes] = {}
        self._non_seekable = non_seekable

    def _open(self, name: str, mode: str = "rb"):
        raw = io.BytesIO(self._objects[name])
        if self._non_seekable:
            # Wrap to simulate non-seekable HTTP StreamingBody (S3/GCS download stream)
            return io.BufferedReader(
                type(
                    "_RawPipe",
                    (io.RawIOBase,),
                    {
                        "readable": lambda self: True,
                        "seekable": lambda self: False,
                        "readinto": lambda self, b: raw.readinto(b),
                    },
                )()
            )
        return ContentFile(self._objects[name], name=name)

    def _save(self, name: str, content) -> str:
        if hasattr(content, "seek"):
            content.seek(0)
        self._objects[name] = content.read()
        return name

    def exists(self, name: str) -> bool:
        return name in self._objects

    def delete(self, name: str) -> None:
        self._objects.pop(name, None)

    def size(self, name: str) -> int:
        return len(self._objects[name])

    def path(self, name: str) -> str:
        raise NotImplementedError("Remote object storage does not expose local filesystem paths.")


@pytest.mark.django_db
def test_end_to_end_workflow_with_non_filesystem_storage(
    client,
    admin_user,
    monkeypatch,
):
    """Proves template upload, CSV/XLSX import, batch generation, ZIP creation, downloads,

    and rollback/delete cleanup all work without FileField.path on remote-like Django Storage.
    """
    remote_storage = _RemoteOnlyMemoryStorage()
    for field in (
        Template._meta.get_field("file"),
        DataSource._meta.get_field("file"),
        GenerationBatch._meta.get_field("output_file"),
    ):
        monkeypatch.setattr(field, "storage", remote_storage)

    from apps.generation.models import GeneratedDocument

    monkeypatch.setattr(GeneratedDocument._meta.get_field("file"), "storage", remote_storage)

    # 1. Upload template without .path()
    doc_type = DocumentType.objects.create(name="Облачный договор")
    tpl = TemplateService.create_template_version(
        document_type=doc_type,
        file_obj=make_uploaded_docx(
            "cloud.docx",
            ["Клиент: {{ client_name }}. Дата: {{ current_date }}."],
        ),
        name="Облачный шаблон",
        user=admin_user,
    )
    assert remote_storage.exists(tpl.file.name)

    # 2. Import CSV and XLSX without .path()
    ds_csv = DataSourceService.create_data_source(
        name="CSV Cloud",
        uploaded_file=make_uploaded_csv(
            "cloud.csv",
            [["Клиент"], ["Альфа"], ["Бета"]],
        ),
        user=admin_user,
    )
    assert ds_csv.row_count == 2
    assert remote_storage.exists(ds_csv.file.name)

    ds_xlsx = DataSourceService.create_data_source(
        name="XLSX Cloud",
        uploaded_file=make_uploaded_xlsx(
            "cloud.xlsx",
            {"Лист1": [["Клиент"], ["Гамма"]]},
        ),
        sheet_name="Лист1",
        user=admin_user,
    )
    assert ds_xlsx.row_count == 1
    assert remote_storage.exists(ds_xlsx.file.name)

    # 3. Invalid sheet rollback deletes object cleanly via Storage.delete()
    with pytest.raises(DataSourceValidationError):
        DataSourceService.create_data_source(
            name="Bad Sheet Cloud",
            uploaded_file=make_uploaded_xlsx(
                "bad.xlsx",
                {"Лист1": [["Клиент"], ["Дельта"]]},
            ),
            sheet_name="MissingSheet",
            user=admin_user,
        )
    assert not any("bad" in name.lower() for name in remote_storage._objects)

    # 4. Generate batch + ZIP archive without .path()
    mc = MappingService.create_or_update_mapping_config(
        name="Маппинг Cloud",
        template=tpl,
        data_source=ds_csv,
        rules_data=[
            {"template_variable": "client_name", "source_column": "Клиент", "required": True}
        ],
        user=admin_user,
    )
    batch = DocumentGenerationService.generate_batch(
        mapping_config=mc,
        data_records=list(ds_csv.records.order_by("row_number")),
        user=admin_user,
    )
    assert batch.status == BatchStatus.COMPLETED
    assert batch.successful_records == 2
    assert remote_storage.exists(batch.output_file.name)

    with remote_storage.open(batch.output_file.name, "rb") as zip_fh:
        with zipfile.ZipFile(io.BytesIO(zip_fh.read()), "r") as zf:
            names = zf.namelist()
            assert len(names) == 2
            doc = Document(io.BytesIO(zf.read(names[0])))
            assert "Альфа" in " ".join(p.text for p in doc.paragraphs)

    # 5. Authorized downloads work over remote storage with nosniff header
    client.force_login(admin_user)
    first_doc = batch.documents.first()
    for url in (
        reverse("templates_manager:download", args=[tpl.pk]),
        reverse("data_sources:download", args=[ds_csv.pk]),
        reverse("generation:download_doc", args=[first_doc.pk]),
        reverse("generation:download_zip", args=[batch.pk]),
    ):
        res = client.get(url)
        assert res.status_code == 200
        assert res["X-Content-Type-Options"] == "nosniff"
        assert b"".join(res.streaming_content)

    # 6. Delete removes object via Storage.delete()
    ds_name = ds_csv.file.name
    assert DataSourceService.delete_data_source(ds_csv.pk, user=admin_user) is True
    assert not remote_storage.exists(ds_name)

    # 7. Storage rollback helper deletes files via delete_storage_file()
    ref = get_storage_ref(ds_xlsx.file)
    delete_storage_file(*ref)
    assert not remote_storage.exists(ds_xlsx.file.name)

    # 8. Non-seekable streaming remote storage works and cleans up temp files
    stream_storage = _RemoteOnlyMemoryStorage(non_seekable=True)
    monkeypatch.setattr(Template._meta.get_field("file"), "storage", stream_storage)
    tpl_stream = TemplateService.create_template_version(
        document_type=doc_type,
        file_obj=make_uploaded_docx("stream.docx", ["Поток: {{ client_name }}"]),
        name="Потоковый шаблон",
        user=admin_user,
    )
    from apps.core.storage import open_for_processing

    with open_for_processing(tpl_stream.file, suffix=".docx") as readable:
        assert isinstance(readable, str)
        with open(readable, "rb") as fh:
            assert fh.read(2) == b"PK"


@pytest.mark.django_db
def test_workspace_organization_data_separated_from_env_config(
    client,
    admin_user,
    settings,
    tmp_path,
):
    """Proves UI branding and document date formatting read Organization workspace data,

    while falling back cleanly to infrastructure settings when unconfigured.
    """
    settings.MEDIA_ROOT = str(tmp_path / "media")
    settings.FLOWDOW_ORGANIZATION_NAME = "Env Default Org"

    # Without DB org row, context falls back to FLOWDOW_ORGANIZATION_NAME
    assert OrganizationService.get_workspace_display_name() == "Env Default Org"

    org = Organization.objects.create(name="ООО Ромашка")
    OrganizationSettings.objects.create(organization=org, default_date_format="YYYY-MM-DD")

    assert OrganizationService.get_workspace_display_name() == "ООО Ромашка"

    client.force_login(admin_user)
    res = client.get(reverse("core:dashboard"))
    assert res.status_code == 200
    html = res.content.decode("utf-8")
    assert "ООО Ромашка" in html
    assert "Env Default Org" not in html

    # Verify default_date_format propagates to generated documents via system_vars
    doc_type = DocumentType.objects.create(name="Формат даты")
    tpl = TemplateService.create_template_version(
        doc_type,
        make_uploaded_docx("date.docx", ["Дата: {{ current_date }} для {{ fio }}"]),
        name="Шаблон даты",
        user=admin_user,
    )
    ds = DataSourceService.create_data_source(
        "Сотрудники",
        make_uploaded_csv("emp.csv", [["ФИО"], ["Петров Петр"]]),
        user=admin_user,
    )
    mc = MappingService.create_or_update_mapping_config(
        "Маппинг даты",
        tpl,
        ds,
        [{"template_variable": "fio", "source_column": "ФИО", "required": True}],
        user=admin_user,
    )
    batch = DocumentGenerationService.generate_batch(mc, list(ds.records.all()), user=admin_user)
    doc = batch.documents.first()
    rendered = Document(doc.file.path)
    full_text = " ".join(p.text for p in rendered.paragraphs)
    expected_iso = get_system_variables(date_format="YYYY-MM-DD")["current_date"]
    assert expected_iso in full_text

    ctx, errors = MappingValidationService.build_record_context(mc, {"ФИО": "Иван"})
    assert errors == []
    assert ctx["current_date"] == expected_iso


@pytest.mark.django_db
def test_service_layer_audit_and_logging_proxy_ip(
    client,
    admin_user,
    monkeypatch,
    caplog,
):
    """Verifies auth/settings audit runs cleanly via services, logs failures, and respects proxy config."""
    # Proxy-aware client IP resolution
    rf = RequestFactory()
    req = rf.get("/", HTTP_X_FORWARDED_FOR="203.0.113.10, 10.0.0.5", REMOTE_ADDR="10.0.0.5")
    with override_settings(SECURE_PROXY_SSL_HEADER=None, USE_X_FORWARDED_HOST=False):
        assert get_client_ip(req) == "10.0.0.5"
    with override_settings(USE_X_FORWARDED_HOST=True):
        assert get_client_ip(req) == "203.0.113.10"

    # Login, profile update, and settings update write audit via services
    assert (
        client.post(
            reverse("accounts:login"),
            {"username": admin_user.username, "password": "adminpassword123"},
        ).status_code
        == 302
    )
    assert AuditLog.objects.filter(action="USER_LOGIN", user=admin_user).exists()

    client.post(
        reverse("accounts:profile"),
        {"first_name": "Updated", "last_name": "Admin", "email": "admin@flowdow.local"},
    )
    assert AuditLog.objects.filter(action="PROFILE_UPDATED", user=admin_user).exists()

    res_settings = client.post(
        reverse("organizations:settings"),
        {
            "name": "Новая организация",
            "default_date_format": "DD.MM.YYYY",
            "default_currency": "RUB",
            "retention_days": "180",
        },
    )
    assert res_settings.status_code == 302
    assert AuditLog.objects.filter(action="SETTINGS_UPDATED", user=admin_user).exists()

    # Audit failure logs exception rather than swallowing silently
    def _boom(*args, **kwargs):
        raise RuntimeError("DB audit outage")

    monkeypatch.setattr(AuditLog.objects, "create", _boom)
    with caplog.at_level(logging.ERROR):
        assert AuditService.log("TEST_EVENT", "User", user=admin_user) is None
    assert "Failed to persist audit entry" in caplog.text

    # JsonLogFormatter produces valid structured JSON
    formatter = JsonLogFormatter()
    record = logging.LogRecord("flowdow.test", logging.INFO, __file__, 1, "Event %s", ("ok",), None)
    parsed = json.loads(formatter.format(record))
    assert parsed["level"] == "INFO"
    assert parsed["message"] == "Event ok"


def test_user_role_create_via_service_is_independent_of_http(db):
    """Sanity check that domain services work cleanly without HTTP request context."""
    user = UserService.create_user(
        username="headless_op",
        email="headless@example.org",
        password="strongpassword123",
        role=UserRole.OPERATOR,
    )
    assert user.role == UserRole.OPERATOR
