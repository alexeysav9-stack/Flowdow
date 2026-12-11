"""Stage 3 UX & correctness tests for DataSources (Finding #3 & UX-08)."""

from __future__ import annotations

import re
import time
import tracemalloc
from html.parser import HTMLParser

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.data_sources.models import DataRecord, DataSource, DataSourceFormat, DataSourceStatus
from apps.data_sources.services import DataSourceService
from apps.documents.models import DocumentType
from apps.mapping.services import MappingService
from apps.templates_manager.services import TemplateService
from tests.conftest import make_uploaded_csv, make_uploaded_docx, make_uploaded_xlsx


class _UploadMarkupParser(HTMLParser):
    """Extracts IDs, classes, and attributes needed to verify UX-08 markup."""

    def __init__(self) -> None:
        super().__init__()
        self.elements: dict[str, dict[str, str]] = {}
        self.labels: dict[str, str] = {}
        self.all_ids: set[str] = set()
        self.inline_script_count = 0
        self.inline_style_count = 0
        self._active_label_for: str | None = None
        self._label_chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k: (v or "") for k, v in attrs}
        if "style" in attr_map:
            self.inline_style_count += 1
        if tag == "script" and "src" not in attr_map:
            self.inline_script_count += 1
        el_id = attr_map.get("id")
        if el_id:
            self.all_ids.add(el_id)
            attr_map["_tag"] = tag
            self.elements[el_id] = attr_map
        if tag == "label" and "for" in attr_map:
            self._active_label_for = attr_map["for"]
            self._label_chunks = []

    def handle_data(self, data: str) -> None:
        if self._active_label_for is not None:
            self._label_chunks.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "label" and self._active_label_for is not None:
            self.labels[self._active_label_for] = "".join(self._label_chunks).strip()
            self._active_label_for = None
            self._label_chunks = []


@pytest.mark.django_db
def test_record_search_past_5000_rows_consistent_memory_bounded_and_numeric(
    client,
    standard_user,
    other_operator_user,
    viewer_user,
    manager_user,
):
    """Finding #3: Search beyond 5000 rows returns identical text, Cyrillic, and numeric matches."""
    ds = DataSource.objects.create(
        name="Большая таблица 5005",
        format=DataSourceFormat.CSV,
        status=DataSourceStatus.READY,
        row_count=5005,
        column_count=3,
        headers=["Табельный", "ФИО", "Отдел"],
        uploaded_by=standard_user,
    )
    rows: list[DataRecord] = []
    for idx in range(1, 5006):
        if idx == 5001:
            payload = {"Табельный": 987654, "ФИО": "Пятитысячный Рекорд", "Отдел": "Логистика"}
        elif idx == 5002:
            payload = {"Табельный": 555002, "ФИО": "ОСОБОЕ СЛОВО ТЕСТ", "Отдел": "Архив"}
        else:
            payload = {"Табельный": idx, "ФИО": f"Сотрудник {idx}", "Отдел": "Цех"}
        rows.append(DataRecord(data_source=ds, row_number=idx, data=payload))
    DataRecord.objects.bulk_create(rows, batch_size=1000)

    # 1. Exact numeric cell value past row 5000 (no divergence between detail search & wizard engine)
    ids_num = DataSourceService.matching_record_ids(ds, "987654")
    page_num = DataSourceService.get_paginated_records(ds, search="987654")
    assert [r.pk for r in page_num.object_list] == ids_num
    assert len(ids_num) == 1
    assert page_num.object_list[0].row_number == 5001

    # 2. Text & Cyrillic case-insensitive match past row 5000
    ids_text = DataSourceService.matching_record_ids(ds, "пятитысячный")
    page_text = DataSourceService.get_paginated_records(ds, search="пятитысячный")
    assert [r.pk for r in page_text.object_list] == ids_text == ids_num

    ids_cyr = DataSourceService.matching_record_ids(ds, "особое слово")
    page_cyr = DataSourceService.get_paginated_records(ds, search="особое слово")
    assert [r.pk for r in page_cyr.object_list] == ids_cyr
    assert len(ids_cyr) == 1
    assert page_cyr.object_list[0].row_number == 5002

    # 3. Bounded memory (< 25 MB) and latency across 5005 rows
    tracemalloc.start()
    started = time.perf_counter()
    measured_ids = DataSourceService.matching_record_ids(ds, "987654")
    measured_page = DataSourceService.get_paginated_records(ds, search="987654")
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    _current, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert len(measured_ids) == 1
    assert len(measured_page.object_list) == 1
    assert peak_bytes < 25 * 1024 * 1024
    assert elapsed_ms < 5000
    print(
        f"[Finding3 benchmark] rows=5005 peak_kib={peak_bytes / 1024:.1f} elapsed_ms={elapsed_ms:.1f}"
    )

    # 4. Detail endpoint search + RBAC enforcement
    client.force_login(standard_user)
    detail_url = reverse("data_sources:detail", kwargs={"pk": ds.pk})
    res_detail = client.get(f"{detail_url}?q=987654")
    assert res_detail.status_code == 200
    assert "Пятитысячный Рекорд" in res_detail.content.decode("utf-8")

    client.force_login(manager_user)
    res_manager = client.get(f"{detail_url}?q=пятитысячный")
    assert res_manager.status_code == 200
    assert "Пятитысячный Рекорд" in res_manager.content.decode("utf-8")

    client.force_login(viewer_user)
    assert client.get(f"{detail_url}?q=пятитысячный").status_code == 403

    client.force_login(other_operator_user)
    assert client.get(f"{detail_url}?q=пятитысячный").status_code == 403

    # 5. GenerationWizardView uses the same search engine and surfaces row 5001
    doc_type = DocumentType.objects.create(name="Уведомление 5005")
    template = TemplateService.create_template_version(
        doc_type,
        make_uploaded_docx("big.docx", ["Сотрудник: {{ full_name }}"]),
        name="Большой шаблон",
        user=standard_user,
    )
    mapping = MappingService.create_or_update_mapping_config(
        name="Маппинг 5005",
        template=template,
        data_source=ds,
        rules_data=[{"template_variable": "full_name", "source_column": "ФИО", "required": True}],
        user=standard_user,
    )
    client.force_login(standard_user)
    wizard_url = f"{reverse('generation:wizard')}?mapping_id={mapping.pk}"
    res_wiz_get = client.get(wizard_url)
    assert res_wiz_get.status_code == 200
    wiz_html = res_wiz_get.content.decode("utf-8")
    draft_match = re.search(r'name="draft"\s+value="([^"]+)"', wiz_html)
    token_match = re.search(r'name="page_token"\s+value="([^"]+)"', wiz_html)
    assert draft_match and token_match

    res_wiz_search = client.post(
        reverse("generation:wizard"),
        {
            "mapping_id": str(mapping.pk),
            "draft": draft_match.group(1),
            "page_token": token_match.group(1),
            "action": "search",
            "search": "987654",
        },
        follow=True,
    )
    assert res_wiz_search.status_code == 200
    wiz_search_html = res_wiz_search.content.decode("utf-8")
    assert "Пятитысячный Рекорд" in wiz_search_html


@pytest.mark.django_db
def test_upload_page_single_sheet_select_and_manual_fallback_markup(client, standard_user):
    """UX-08: Upload template renders single #sheetSelect, hidden manual fallback, and valid CSP/a11y."""
    client.force_login(standard_user)
    res = client.get(reverse("data_sources:upload"))
    assert res.status_code == 200
    html = res.content.decode("utf-8")

    parser = _UploadMarkupParser()
    parser.feed(html)

    assert parser.inline_script_count == 0
    assert parser.inline_style_count == 0
    missing_for = [target for target in parser.labels if target not in parser.all_ids]
    assert missing_for == []

    assert "sheetSelect" in parser.elements
    assert parser.elements["sheetSelect"]["_tag"] == "select"
    assert "sheetSelectWrap" in parser.elements
    assert "d-none" in parser.elements["sheetSelectWrap"].get("class", "").split()

    assert "sheetManualWrap" in parser.elements
    assert "d-none" not in parser.elements["sheetManualWrap"].get("class", "").split()
    assert "id_sheet_name" in parser.elements
    assert "toggleManualSheetBtn" in parser.elements

    assert "sheetChips" not in html
    assert "data-sheet-chip" not in html


@pytest.mark.django_db
def test_inspect_sheets_endpoint_rbac_and_formats(client, standard_user, viewer_user):
    """UX-08: Inspect sheets returns ordered names for XLSX, [] for CSV, 400 on invalid, 403 for viewer."""
    inspect_url = reverse("data_sources:inspect_sheets")

    client.force_login(viewer_user)
    xlsx = make_uploaded_xlsx(
        "tabs.xlsx",
        {"Первый": [["ФИО"], ["Иванов"]], "Второй": [["ФИО"], ["Петров"]]},
    )
    assert client.post(inspect_url, {"file": xlsx}).status_code == 403

    client.force_login(standard_user)
    xlsx_ok = make_uploaded_xlsx(
        "tabs2.xlsx",
        {"ЛистА": [["ФИО"], ["Иванов"]], "ЛистБ": [["ФИО"], ["Петров"]]},
    )
    res_xlsx = client.post(inspect_url, {"file": xlsx_ok})
    assert res_xlsx.status_code == 200
    assert res_xlsx.json()["sheets"] == ["ЛистА", "ЛистБ"]

    csv_ok = make_uploaded_csv("table.csv", rows=[["ФИО"], ["Иванов"]])
    res_csv = client.post(inspect_url, {"file": csv_ok})
    assert res_csv.status_code == 200
    assert res_csv.json()["sheets"] == []

    bad = SimpleUploadedFile(
        "broken.xlsx",
        b"not-a-valid-zip-workbook",
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    res_bad = client.post(inspect_url, {"file": bad})
    assert res_bad.status_code == 400
    assert res_bad.json().get("error")
