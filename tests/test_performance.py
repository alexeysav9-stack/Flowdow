"""Performance, N+1 query elimination, memory streaming, and pagination tests."""

import glob
import os
import tempfile
import time
import tracemalloc
import zipfile

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

import apps.core.template_security as template_security
import apps.data_sources.services as ds_services_mod
from apps.data_sources.models import DataRecord, DataSource
from apps.data_sources.services import DataSourceService, DataSourceValidationError
from apps.documents.models import DocumentType
from apps.generation.models import BatchStatus, GenerationBatch
from apps.generation.services import DocumentGenerationService, GenerationError
from apps.mapping.services import MappingService
from apps.templates_manager.models import TemplateStatus
from apps.templates_manager.services import TemplateService
from tests.conftest import make_uploaded_csv, make_uploaded_docx, make_uploaded_xlsx


@pytest.mark.django_db
def test_views_eliminate_n_plus_one_queries(client, admin_user, settings, tmp_path):
    """Proves list and detail views keep constant O(1) SQL queries regardless of row counts."""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    client.force_login(admin_user)

    # Seed small set first (2 items)
    small_types = [DocumentType.objects.create(name=f"PerfTypeA_{i}") for i in range(2)]
    for idx, dt in enumerate(small_types):
        TemplateService.create_template_version(
            dt,
            make_uploaded_docx(f"tpl_a_{idx}.docx", ["Hi {{ name }}"]),
            name=f"Tpl A{idx}",
            user=admin_user,
        )
    tpl0 = small_types[0].templates.first()
    ds = DataSourceService.create_data_source(
        "PerfDS_0",
        make_uploaded_csv("ds0.csv", [["Name"], ["Alice"], ["Bob"]]),
        user=admin_user,
    )
    mc = MappingService.create_or_update_mapping_config(
        "PerfMapA_0",
        tpl0,
        ds,
        [{"template_variable": "name", "source_column": "Name", "required": True}],
        user=admin_user,
    )
    MappingService.create_or_update_mapping_config(
        "PerfMapA_1",
        tpl0,
        ds,
        [{"template_variable": "name", "source_column": "Name", "required": True}],
        user=admin_user,
    )

    with CaptureQueriesContext(connection) as q_docs_small:
        assert client.get(reverse("documents:list")).status_code == 200
    with CaptureQueriesContext(connection) as q_map_small:
        assert client.get(reverse("mapping:list")).status_code == 200

    # Grow dataset 10x (20 DocumentTypes + 12 template versions on type[0] + 15 MappingConfigs)
    for i in range(2, 20):
        dt = DocumentType.objects.create(name=f"PerfTypeB_{i}")
        TemplateService.create_template_version(
            dt,
            make_uploaded_docx(f"tpl_b_{i}.docx", ["Hi {{ name }}"]),
            name=f"Tpl B{i}",
            user=admin_user,
        )
    for v in range(12):
        TemplateService.create_template_version(
            small_types[0],
            make_uploaded_docx(f"ver_{v}.docx", ["Hi {{ name }}"]),
            name=f"Version {v}",
            status=TemplateStatus.ACTIVE if v == 11 else TemplateStatus.DRAFT,
            user=admin_user,
        )
    for m_idx in range(15):
        MappingService.create_or_update_mapping_config(
            f"PerfMapB_{m_idx}",
            tpl0,
            ds,
            [{"template_variable": "name", "source_column": "Name", "required": True}],
            user=admin_user,
        )

    with CaptureQueriesContext(connection) as q_docs_large:
        assert client.get(reverse("documents:list")).status_code == 200
    with CaptureQueriesContext(connection) as q_doc_detail:
        assert client.get(reverse("documents:detail", args=[small_types[0].pk])).status_code == 200
    with CaptureQueriesContext(connection) as q_tpl_list:
        assert client.get(reverse("templates_manager:list")).status_code == 200
    with CaptureQueriesContext(connection) as q_map_large:
        assert client.get(reverse("mapping:list")).status_code == 200
    with CaptureQueriesContext(connection) as q_map_detail:
        assert client.get(reverse("mapping:detail", args=[mc.pk])).status_code == 200
    with CaptureQueriesContext(connection) as q_ds_list:
        assert client.get(reverse("data_sources:list")).status_code == 200

    # Constant query count despite 10x data growth
    assert len(q_docs_large) == len(q_docs_small) <= 6
    assert len(q_map_large) == len(q_map_small) <= 5
    assert len(q_doc_detail) <= 7
    assert len(q_tpl_list) <= 5
    assert len(q_map_detail) <= 5
    assert len(q_ds_list) <= 5


@pytest.mark.django_db
def test_batch_generation_caches_rules_and_prepares_template_once(
    monkeypatch,
    admin_user,
    settings,
    tmp_path,
):
    """Proves batch generation compiles/validates the template once and eliminates per-row MappingRule queries."""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    dt = DocumentType.objects.create(name="Договор")
    tpl = TemplateService.create_template_version(
        dt,
        make_uploaded_docx("contract.docx", ["Сотрудник {{ full_name }} ({{ dept }})"]),
        name="Шаблон договора",
        user=admin_user,
    )
    rows = [["ФИО", "Отдел"]] + [[f"Сотрудник {i}", f"Отдел {i % 3}"] for i in range(1, 51)]
    ds = DataSourceService.create_data_source(
        "Штат 50",
        make_uploaded_csv("staff50.csv", rows),
        user=admin_user,
    )
    mc = MappingService.create_or_update_mapping_config(
        "Маппинг штата",
        tpl,
        ds,
        [
            {"template_variable": "full_name", "source_column": "ФИО", "required": True},
            {"template_variable": "dept", "source_column": "Отдел", "required": True},
        ],
        user=admin_user,
    )

    prep_calls = 0
    orig_prepare = template_security.prepare_docx_template

    def _spy_prepare(source):
        nonlocal prep_calls
        prep_calls += 1
        return orig_prepare(source)

    monkeypatch.setattr("apps.generation.services.prepare_docx_template", _spy_prepare)

    recs = list(ds.records.order_by("row_number"))
    with CaptureQueriesContext(connection) as q_20:
        b20 = DocumentGenerationService.generate_batch(mc, recs[:20], user=admin_user)
    assert prep_calls == 1
    assert b20.successful_records == 20

    prep_calls = 0
    with CaptureQueriesContext(connection) as q_50:
        b50 = DocumentGenerationService.generate_batch(mc, recs[:50], user=admin_user)
    assert prep_calls == 1
    assert b50.successful_records == 50

    # Zero per-record MappingRule / individual INSERT queries inside a chunk
    assert len(q_20) == len(q_50) <= 14
    rule_queries = [q for q in q_50.captured_queries if "mapping_mappingrule" in q["sql"]]
    assert len(rule_queries) <= 2


@pytest.mark.django_db
def test_streaming_csv_and_xlsx_import_memory_and_atomic_chunk_rollback(
    monkeypatch,
    admin_user,
    settings,
    tmp_path,
):
    """Proves CSV/XLSX imports stream in chunks with low peak memory and roll back atomically on mid-stream error."""
    settings.MEDIA_ROOT = str(tmp_path / "media")

    rows_1200 = [["ФИО", "Отдел", "Код"]] + [
        [f"Персона {i}", f"Отдел {i % 10}", str(1000 + i)] for i in range(1, 1201)
    ]
    tracemalloc.start()
    ds_csv = DataSourceService.create_data_source(
        "CSV 1200",
        make_uploaded_csv("stream_1200.csv", rows_1200),
        user=admin_user,
    )
    _, peak_csv = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert ds_csv.row_count == 1200
    assert ds_csv.records.count() == 1200
    assert ds_csv.records.get(row_number=1200).data["ФИО"] == "Персона 1200"
    assert peak_csv < 25 * 1024 * 1024

    rows_600 = rows_1200[:601]
    tracemalloc.start()
    ds_xlsx = DataSourceService.create_data_source(
        "XLSX 600",
        make_uploaded_xlsx("stream_600.xlsx", {"Sheet1": rows_600}),
        sheet_name="Sheet1",
        user=admin_user,
    )
    _, peak_xlsx = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert ds_xlsx.row_count == 600
    assert ds_xlsx.records.count() == 600
    assert peak_xlsx < 25 * 1024 * 1024

    # Mid-stream limit breach after first 500-row chunk must leave zero orphan DB rows or files
    before_ds_count = DataSource.objects.count()
    before_rec_count = DataRecord.objects.count()
    monkeypatch.setattr(ds_services_mod, "MAX_DATA_SOURCE_ROWS", 550)

    with pytest.raises(DataSourceValidationError):
        DataSourceService.create_data_source(
            "OverLimit After Chunk 1",
            make_uploaded_csv("over_limit.csv", rows_600),
            user=admin_user,
        )

    assert DataSource.objects.count() == before_ds_count
    assert DataRecord.objects.count() == before_rec_count
    saved_csvs = [
        fn
        for _root, _dirs, files in os.walk(tmp_path / "media")
        for fn in files
        if "overlimit" in fn.lower() or "over_limit" in fn.lower()
    ]
    assert saved_csvs == []


@pytest.mark.django_db
def test_zip_disk_streaming_memory_and_temp_file_cleanup(
    monkeypatch,
    admin_user,
    settings,
    tmp_path,
):
    """Proves batch ZIP archives stream via disk temp files, stay low memory, and clean up temp files."""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    dt = DocumentType.objects.create(name="Сертификат")
    tpl = TemplateService.create_template_version(
        dt,
        make_uploaded_docx("cert.docx", ["Сертификат выдан: {{ name }}"]),
        name="Шаблон сертификата",
        user=admin_user,
    )
    rows = [["Имя"]] + [[f"Участник {i}"] for i in range(1, 61)]
    ds = DataSourceService.create_data_source(
        "Участники", make_uploaded_csv("u60.csv", rows), user=admin_user
    )
    mc = MappingService.create_or_update_mapping_config(
        "Маппинг",
        tpl,
        ds,
        [{"template_variable": "name", "source_column": "Имя", "required": True}],
        user=admin_user,
    )

    tmp_pattern = os.path.join(tempfile.gettempdir(), "flowdow_batch_*.zip")
    before_tmps = set(glob.glob(tmp_pattern))

    tracemalloc.start()
    batch = DocumentGenerationService.generate_batch(
        mc,
        ds.records.order_by("row_number"),
        user=admin_user,
    )
    _, peak_mem = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    after_tmps = set(glob.glob(tmp_pattern))
    assert after_tmps - before_tmps == set()
    assert batch.successful_records == 60
    assert peak_mem < 25 * 1024 * 1024
    with zipfile.ZipFile(batch.output_file.path, "r") as zf:
        assert len(zf.namelist()) == 60

    # Temp ZIP is also removed when ZipFile fails mid-write
    real_zip = zipfile.ZipFile

    def _fail_write_zip(*args, **kwargs):
        mode = kwargs.get("mode") if "mode" in kwargs else (args[1] if len(args) > 1 else "r")
        if "w" in str(mode):
            raise OSError("Simulated write failure")
        return real_zip(*args, **kwargs)

    monkeypatch.setattr(zipfile, "ZipFile", _fail_write_zip)
    with pytest.raises(GenerationError):
        DocumentGenerationService.generate_batch(
            mc,
            list(ds.records.order_by("row_number")[:5]),
            user=admin_user,
        )
    assert set(glob.glob(tmp_pattern)) - before_tmps == set()
    failed_batch = GenerationBatch.objects.order_by("-id").first()
    assert failed_batch.status == BatchStatus.FAILED


@pytest.mark.django_db
def test_configurable_pagination_across_all_views(client, admin_user, settings, tmp_path):
    """Verifies configurable page size across data sources, templates, mappings, batches, and batch docs."""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    settings.FLOWDOW_DEFAULT_PAGE_SIZE = 2
    settings.FLOWDOW_MAX_PAGE_SIZE = 10
    client.force_login(admin_user)

    dt = DocumentType.objects.create(name="Пагинация")
    templates = []
    for i in range(4):
        templates.append(
            TemplateService.create_template_version(
                dt,
                make_uploaded_docx(f"p_{i}.docx", ["Привет {{ name }}"]),
                name=f"TplPag_{i}",
                status=TemplateStatus.ACTIVE,
                user=admin_user,
            )
        )
    active_tpl = templates[-1]

    data_sources = []
    for i in range(4):
        ds = DataSourceService.create_data_source(
            f"DsPag_{i}",
            make_uploaded_csv(f"dsp_{i}.csv", [["Имя"], ["Алиса"], ["Боб"], ["Виктор"]]),
            user=admin_user,
        )
        data_sources.append(ds)

    mappings = []
    for i in range(4):
        mc = MappingService.create_or_update_mapping_config(
            f"MapPag_{i}",
            active_tpl,
            data_sources[-1],
            [{"template_variable": "name", "source_column": "Имя", "required": True}],
            user=admin_user,
        )
        mappings.append(mc)

    batches = []
    for _ in range(3):
        batches.append(
            DocumentGenerationService.generate_batch(
                mappings[-1],
                list(data_sources[-1].records.order_by("row_number")),
                user=admin_user,
            )
        )
    latest_batch = batches[-1]

    endpoints = [
        (reverse("data_sources:list"), 4, 2),
        (reverse("templates_manager:list"), 4, 2),
        (reverse("mapping:list"), 4, 2),
        (reverse("generation:list"), 3, 2),
        (reverse("generation:detail", args=[latest_batch.pk]), 3, 2),
        (reverse("documents:detail", args=[dt.pk]), 4, 2),
    ]
    for url, expected_total, expected_pages in endpoints:
        res_p1 = client.get(url)
        assert res_p1.status_code == 200
        page_obj = res_p1.context["page_obj"]
        assert page_obj.paginator.count == expected_total
        assert page_obj.paginator.num_pages == expected_pages
        assert len(page_obj.object_list) == 2

        res_p2 = client.get(f"{url}?page=2")
        assert res_p2.status_code == 200
        assert res_p2.context["page_obj"].number == 2

        # Query-string page_size override & clamping to FLOWDOW_MAX_PAGE_SIZE
        res_custom = client.get(f"{url}?page_size=3")
        assert len(res_custom.context["page_obj"].object_list) == 3

        res_clamped = client.get(f"{url}?page_size=500")
        assert res_clamped.context["page_obj"].paginator.per_page == settings.FLOWDOW_MAX_PAGE_SIZE

        if expected_total > 1:
            res_suffix = client.get(f"{url}?page_size=1&page=1")
            assert 'href="?page=2&page_size=1"' in res_suffix.content.decode("utf-8")

    # DocumentListView pagination uses configurable settings
    DocumentType.objects.create(name="Пагинация_Доп")
    res_doc_list = client.get(f"{reverse('documents:list')}?page_size=1&page=1")
    assert res_doc_list.status_code == 200
    assert res_doc_list.context["page_obj"].paginator.num_pages == 2
    assert 'href="?page=2&page_size=1"' in res_doc_list.content.decode("utf-8")

    # DataSourceDetailView records pagination uses configurable settings and query suffix
    res_ds_det = client.get(
        f"{reverse('data_sources:detail', args=[data_sources[-1].pk])}?page_size=1"
    )
    assert res_ds_det.status_code == 200
    assert res_ds_det.context["records_page"].paginator.per_page == 1
    assert 'href="?page=2&page_size=1"' in res_ds_det.content.decode("utf-8")

    # Constant query count in generation:detail even when checking page 1 vs page 2
    with CaptureQueriesContext(connection) as q_batch_detail:
        assert client.get(reverse("generation:detail", args=[latest_batch.pk])).status_code == 200
    assert len(q_batch_detail) <= 6


@pytest.mark.django_db
def test_benchmark_generation_scaling_20_100_1000_and_large_import(admin_user, settings, tmp_path):
    """Reproducible benchmark measuring 20, 100, and 1000 record batches and large CSV/XLSX import."""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    dt = DocumentType.objects.create(name="Бенчмарк")
    tpl = TemplateService.create_template_version(
        dt,
        make_uploaded_docx(
            "bench.docx",
            ["Участник: {{ full_name }}", "Подразделение: {{ dept }}"],
        ),
        name="Бенчмарк шаблон",
        user=admin_user,
    )
    rows_2k = [["ФИО", "Отдел"]] + [[f"Сотрудник_{i}", f"Отдел_{i % 10}"] for i in range(1, 2001)]

    t0 = time.perf_counter()
    ds_csv = DataSourceService.create_data_source(
        "CSV 2000", make_uploaded_csv("b2k.csv", rows_2k), user=admin_user
    )
    csv_sec = time.perf_counter() - t0
    assert ds_csv.row_count == 2000

    t0 = time.perf_counter()
    ds_xlsx = DataSourceService.create_data_source(
        "XLSX 2000",
        make_uploaded_xlsx("b2k.xlsx", {"Лист1": rows_2k}),
        sheet_name="Лист1",
        user=admin_user,
    )
    xlsx_sec = time.perf_counter() - t0
    assert ds_xlsx.row_count == 2000

    mc = MappingService.create_or_update_mapping_config(
        "Бенчмарк маппинг",
        tpl,
        ds_csv,
        [
            {"template_variable": "full_name", "source_column": "ФИО", "required": True},
            {"template_variable": "dept", "source_column": "Отдел", "required": True},
        ],
        user=admin_user,
    )

    records_1000 = list(ds_csv.records.order_by("row_number")[:1000])
    timings: dict[int, tuple[float, int]] = {}
    for count in (20, 100, 1000):
        t0 = time.perf_counter()
        with CaptureQueriesContext(connection) as q_ctx:
            batch = DocumentGenerationService.generate_batch(
                mc,
                records_1000[:count],
                user=admin_user,
            )
        elapsed = time.perf_counter() - t0
        timings[count] = (elapsed, len(q_ctx))
        assert batch.status == BatchStatus.COMPLETED
        assert batch.successful_records == count
        assert batch.failed_records == 0
        with zipfile.ZipFile(batch.output_file.path, "r") as zf:
            assert len(zf.namelist()) == count

    # Verify query scaling stays O(N/chunk_size), not O(N)
    assert timings[20][1] <= 15
    assert timings[100][1] <= 15
    assert timings[1000][1] <= 35
    assert csv_sec >= 0 and xlsx_sec >= 0
