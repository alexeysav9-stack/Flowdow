"""Targeted regression and PostgreSQL concurrency tests for AUD-004."""

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from django.db import IntegrityError, connection, connections, transaction
from django.urls import reverse

from apps.documents.models import DocumentType
from apps.documents.services import DocumentTypeService
from apps.organizations.models import Organization, OrganizationSettings
from apps.organizations.services import OrganizationService
from apps.templates_manager.models import Template, TemplateStatus
from apps.templates_manager.services import TemplateService
from tests.conftest import make_uploaded_docx


def _run_across_barrier(worker_fns):
    """Runs callables concurrently across separate threads synchronized at a Barrier."""
    barrier = threading.Barrier(len(worker_fns))

    def _wrapped(fn):
        try:
            barrier.wait(timeout=10)
            return fn()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=len(worker_fns)) as pool:
        futures = [pool.submit(_wrapped, fn) for fn in worker_fns]
        return [f.result() for f in futures]


@pytest.mark.django_db
def test_aud004_db_constraints_prevent_duplicate_active_template_and_organization(
    settings, tmp_path: Path
):
    """AUD-004: Database constraints enforce <= 1 ACTIVE template per DocumentType and <= 1 default Organization."""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    doc_type = DocumentType.objects.create(name="Проверка ограничений")

    Template.objects.create(
        document_type=doc_type,
        name="V1",
        version=1,
        status=TemplateStatus.ACTIVE,
        file=make_uploaded_docx("v1.docx", ["{{ a }}"]),
    )
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Template.objects.create(
                document_type=doc_type,
                name="V2",
                version=2,
                status=TemplateStatus.ACTIVE,
                file=make_uploaded_docx("v2.docx", ["{{ a }}"]),
            )

    # Multiple ARCHIVED or DRAFT templates are still allowed on the same DocumentType
    Template.objects.create(
        document_type=doc_type,
        name="V2 Draft",
        version=2,
        status=TemplateStatus.DRAFT,
        file=make_uploaded_docx("v2d.docx", ["{{ a }}"]),
    )
    Template.objects.create(
        document_type=doc_type,
        name="V3 Archived",
        version=3,
        status=TemplateStatus.ARCHIVED,
        file=make_uploaded_docx("v3a.docx", ["{{ a }}"]),
    )

    Organization.objects.create(name="Primary Org")
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Organization.objects.create(name="Duplicate Org")


@pytest.mark.django_db
def test_aud004_failed_template_insert_does_not_leak_storage_file(
    admin_user, monkeypatch, settings, tmp_path: Path
):
    """AUD-004: IntegrityError inside Template.save() deletes the already-saved DOCX from Storage."""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    doc_type = DocumentType.objects.create(name="Проверка утечки")

    def _boom_save(self, *args, **kwargs):
        raise IntegrityError("Simulated unique version collision during INSERT")

    monkeypatch.setattr(Template, "save", _boom_save)

    with pytest.raises(IntegrityError):
        TemplateService.create_template_version(
            document_type=doc_type,
            file_obj=make_uploaded_docx("leaked_candidate.docx", ["{{ x }}"]),
            name="Collision Candidate",
            user=admin_user,
        )

    assert Template.objects.filter(document_type=doc_type).count() == 0
    templates_dir = Path(settings.MEDIA_ROOT) / "templates"
    if templates_dir.exists():
        assert list(templates_dir.rglob("*.*")) == []


@pytest.mark.django_db
def test_aud004_document_type_slug_collisions_handled_without_500(client, admin_user, monkeypatch):
    """AUD-004: Distinct DocumentType names producing identical base slugs resolve without HTTP 500."""
    dt1 = DocumentTypeService.create_document_type(name="Test Type", user=admin_user)
    dt2 = DocumentTypeService.create_document_type(name="Test-Type", user=admin_user)
    dt3 = DocumentTypeService.create_document_type(name="Test  Type", user=admin_user)

    assert dt1.slug == "test-type"
    assert dt2.slug == "test-type-2"
    assert dt3.slug == "test-type-3"
    assert len({dt1.slug, dt2.slug, dt3.slug}) == 3

    # HTTP POST view also succeeds cleanly without HTTP 500
    client.force_login(admin_user)
    res = client.post(
        reverse("documents:create"),
        {"name": "Test Type!", "description": "Collision test"},
    )
    assert res.status_code == 302
    dt4 = DocumentType.objects.get(name="Test Type!")
    assert dt4.slug == "test-type-4"

    # Maximum name length slug collision boundary
    long_a = "a" * 118 + " 1"
    long_b = "a" * 118 + "-1"
    dt_long1 = DocumentType.objects.create(name=long_a)
    dt_long2 = DocumentType.objects.create(name=long_b)
    assert dt_long1.slug != dt_long2.slug
    assert len(dt_long2.slug) <= 140

    # Concurrent identical-name race at view layer degrades cleanly to form validation error (not 500)
    def _race_integrity(*args, **kwargs):
        raise IntegrityError("Simulated concurrent name collision")

    monkeypatch.setattr(DocumentTypeService, "create_document_type", _race_integrity)
    res_race = client.post(
        reverse("documents:create"),
        {"name": "Unique Until Race", "description": ""},
    )
    assert res_race.status_code == 200
    assert res_race.context["form"].errors


@pytest.mark.django_db(transaction=True)
def test_aud004_postgresql_concurrent_template_version_creation(settings, tmp_path: Path):
    """AUD-004 (PostgreSQL): Concurrent version uploads compute sequential versions with 1 active template."""
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL concurrency test requires PostgreSQL backend")

    settings.MEDIA_ROOT = str(tmp_path / "media")
    doc_type = DocumentType.objects.create(name="PG Concurrent Versions")

    def _create_worker(idx: int):
        return TemplateService.create_template_version(
            document_type=doc_type,
            file_obj=make_uploaded_docx(f"concurrent_{idx}.docx", ["{{ full_name }}"]),
            name=f"Concurrent v{idx}",
            status=TemplateStatus.ACTIVE,
        )

    created = _run_across_barrier([lambda idx=i: _create_worker(idx) for i in range(4)])

    assert len(created) == 4
    versions = sorted(
        Template.objects.filter(document_type=doc_type).values_list("version", flat=True)
    )
    assert versions == [1, 2, 3, 4]
    active_count = Template.objects.filter(
        document_type=doc_type, status=TemplateStatus.ACTIVE
    ).count()
    assert active_count == 1
    archived_count = Template.objects.filter(
        document_type=doc_type, status=TemplateStatus.ARCHIVED
    ).count()
    assert archived_count == 3

    saved_files = list((Path(settings.MEDIA_ROOT) / "templates" / str(doc_type.pk)).glob("*.docx"))
    assert len(saved_files) == 4


@pytest.mark.django_db(transaction=True)
def test_aud004_postgresql_concurrent_template_activation(settings, tmp_path: Path):
    """AUD-004 (PostgreSQL): Concurrent activate_template calls never leave multiple ACTIVE templates."""
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL concurrency test requires PostgreSQL backend")

    settings.MEDIA_ROOT = str(tmp_path / "media")
    doc_type = DocumentType.objects.create(name="PG Concurrent Activation")
    templates = [
        TemplateService.create_template_version(
            document_type=doc_type,
            file_obj=make_uploaded_docx(f"draft_{i}.docx", ["{{ full_name }}"]),
            name=f"Draft {i}",
            status=TemplateStatus.DRAFT,
        )
        for i in range(4)
    ]

    _run_across_barrier([lambda tpl=t: TemplateService.activate_template(tpl) for t in templates])

    active_templates = list(
        Template.objects.filter(document_type=doc_type, status=TemplateStatus.ACTIVE)
    )
    assert len(active_templates) == 1
    assert (
        Template.objects.filter(document_type=doc_type, status=TemplateStatus.ARCHIVED).count()
        + Template.objects.filter(document_type=doc_type, status=TemplateStatus.DRAFT).count()
        == 3
    )


@pytest.mark.django_db(transaction=True)
def test_aud004_postgresql_concurrent_default_organization_initialization():
    """AUD-004 (PostgreSQL): Concurrent get_or_create_default() creates exactly one Organization & Settings."""
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL concurrency test requires PostgreSQL backend")

    assert Organization.objects.count() == 0

    orgs = _run_across_barrier([OrganizationService.get_or_create_default for _ in range(5)])

    assert Organization.objects.count() == 1
    assert OrganizationSettings.objects.count() == 1
    org_ids = {org.pk for org in orgs}
    assert len(org_ids) == 1
    assert all(hasattr(org, "settings") for org in orgs)


@pytest.mark.django_db(transaction=True)
def test_aud004_postgresql_concurrent_document_type_slug_collisions():
    """AUD-004 (PostgreSQL): Concurrent creation of slug-colliding DocumentTypes succeeds without IntegrityError."""
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL concurrency test requires PostgreSQL backend")

    names = ["Contract Type", "Contract-Type", "Contract_Type", "Contract  Type"]
    created = _run_across_barrier(
        [lambda n=name: DocumentTypeService.create_document_type(name=n) for name in names]
    )

    assert len(created) == 4
    assert DocumentType.objects.count() == 4
    slugs = set(DocumentType.objects.values_list("slug", flat=True))
    assert len(slugs) == 4
