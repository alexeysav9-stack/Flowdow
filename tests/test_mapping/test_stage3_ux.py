"""Stage 3 UX & accessibility tests for Mapping builder & list (UX-09, UX-16, UX-18)."""

from __future__ import annotations

from html.parser import HTMLParser

import pytest
from django.urls import reverse

from apps.data_sources.services import DataSourceService
from apps.documents.models import DocumentType
from apps.mapping.models import MappingConfig, MappingRule
from apps.mapping.services import MappingService, MappingValidationService
from apps.templates_manager.models import TemplateStatus
from apps.templates_manager.services import TemplateService
from tests.conftest import make_uploaded_csv, make_uploaded_docx


class _MappingCreateParser(HTMLParser):
    """Captures <details> open states, control attributes, and <label for=...> texts."""

    def __init__(self) -> None:
        super().__init__()
        self.details_open: dict[str, bool] = {}
        self.controls: dict[str, dict[str, str]] = {}
        self.labels: dict[str, str] = {}
        self.all_ids: set[str] = set()
        self.inline_script_count = 0
        self.inline_style_count = 0
        self._active_label_for: str | None = None
        self._label_chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k: (v if v is not None else "") for k, v in attrs}
        attr_names = {k for k, _ in attrs}
        if "style" in attr_names:
            self.inline_style_count += 1
        if tag == "script" and "src" not in attr_names:
            self.inline_script_count += 1
        el_id = attr_map.get("id", "")
        if el_id:
            self.all_ids.add(el_id)
            if tag == "details":
                self.details_open[el_id] = "open" in attr_names
            if tag in ("select", "input", "button"):
                self.controls[el_id] = attr_map
        if tag == "label" and "for" in attr_names:
            self._active_label_for = attr_map["for"]
            self._label_chunks = []

    def handle_data(self, data: str) -> None:
        if self._active_label_for is not None:
            self._label_chunks.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "label" and self._active_label_for is not None:
            self.labels[self._active_label_for] = " ".join("".join(self._label_chunks).split())
            self._active_label_for = None
            self._label_chunks = []


@pytest.mark.django_db
def test_mapping_create_ux09_distinct_labels_ux16_controls_and_ux18_collapsible_sections(
    client,
    standard_user,
):
    """UX-09/16/18: Distinct accessible names, reset+undo markup, and collapsed help/desc when resources chosen."""
    doc_type = DocumentType.objects.create(name="Приказ UX-3")
    template = TemplateService.create_template_version(
        doc_type,
        make_uploaded_docx("order3.docx", ["Кому: {{ full_name }}, отдел {{ dept }}"]),
        name="Шаблон приказа UX-3",
        user=standard_user,
    )
    ds = DataSourceService.create_data_source(
        name="Штат UX-3",
        uploaded_file=make_uploaded_csv("staff.csv", rows=[["ФИО", "Отдел"], ["Иванов", "ИТ"]]),
        user=standard_user,
    )

    client.force_login(standard_user)
    create_url = reverse("mapping:create")

    # 1. Initial GET without chosen resources keeps help & description expanded
    res_empty = client.get(create_url)
    assert res_empty.status_code == 200
    parser_empty = _MappingCreateParser()
    parser_empty.feed(res_empty.content.decode("utf-8"))
    assert parser_empty.details_open["mappingDescriptionDetails"] is True
    assert parser_empty.details_open["mappingHelpDetails"] is True

    # 2. GET with both template & data_source collapses optional description & secondary help
    res_ready = client.get(f"{create_url}?template_id={template.pk}&data_source_id={ds.pk}")
    assert res_ready.status_code == 200
    html_ready = res_ready.content.decode("utf-8")
    parser_ready = _MappingCreateParser()
    parser_ready.feed(html_ready)

    assert parser_ready.inline_script_count == 0
    assert parser_ready.inline_style_count == 0
    assert parser_ready.details_open["mappingDescriptionDetails"] is False
    assert parser_ready.details_open["mappingHelpDetails"] is False
    assert all(target in parser_ready.all_ids for target in parser_ready.labels)

    # UX-09: Three distinct accessible names per variable row & NO overriding aria-label="{{ item.name }}"
    for var_name in ("full_name", "dept"):
        col_id = f"col_{var_name}"
        def_id = f"def_{var_name}"
        req_id = f"req_{var_name}"
        assert "aria-label" not in parser_ready.controls[col_id]
        assert "aria-label" not in parser_ready.controls[def_id]
        assert "aria-label" not in parser_ready.controls[req_id]
        names = {
            parser_ready.labels[col_id],
            parser_ready.labels[def_id],
            parser_ready.labels[req_id],
        }
        assert len(names) == 3
        assert all(var_name in label_text for label_text in names)

    # UX-16 controls exist
    assert "clearMappingRulesBtn" in parser_ready.controls
    assert "undoClearMappingBtn" in parser_ready.controls
    assert "autoMatchBtn" in parser_ready.controls
    assert "Сбросить привязки столбцов" in html_ready
    assert "Отменить сброс" in html_ready
    assert "Автоподбор: совпадений не найдено, задайте колонки вручную" in html_ready

    # EN locale also renders distinct accessible labels for all 3 controls
    client.cookies["django_language"] = "en"
    res_en = client.get(f"{create_url}?template_id={template.pk}&data_source_id={ds.pk}")
    assert res_en.status_code == 200
    html_en = res_en.content.decode("utf-8")
    assert "Auto-match: no matches found, select columns manually" in html_en
    parser_en = _MappingCreateParser()
    parser_en.feed(html_en)
    en_names = {
        parser_en.labels["col_full_name"],
        parser_en.labels["def_full_name"],
        parser_en.labels["req_full_name"],
    }
    assert len(en_names) == 3
    assert all("full_name" in label_text for label_text in en_names)


@pytest.mark.django_db
def test_mapping_list_status_filter_needs_setup_ready_and_query_budget(
    client,
    standard_user,
    django_assert_max_num_queries,
):
    """UX-18: MappingListView ?status=needs_setup|ready filters broken/archived/zero-rule schemas cleanly."""
    dt_ready = DocumentType.objects.create(name="Договор готовый")
    tpl_ready = TemplateService.create_template_version(
        dt_ready,
        make_uploaded_docx("ready.docx", ["Привет, {{ full_name }}"]),
        name="Готовый шаблон",
        user=standard_user,
    )
    dt_arch = DocumentType.objects.create(name="Договор архивный")
    tpl_v1 = TemplateService.create_template_version(
        dt_arch,
        make_uploaded_docx("v1.docx", ["Версия 1 {{ full_name }}"]),
        name="Архивный шаблон v1",
        user=standard_user,
    )
    TemplateService.create_template_version(
        dt_arch,
        make_uploaded_docx("v2.docx", ["Версия 2 {{ full_name }}"]),
        name="Актуальный шаблон v2",
        user=standard_user,
    )
    tpl_v1.refresh_from_db()
    assert tpl_v1.status == TemplateStatus.ARCHIVED

    ds = DataSourceService.create_data_source(
        name="База UX-18",
        uploaded_file=make_uploaded_csv("ux18.csv", rows=[["ФИО"], ["Смирнов"]]),
        user=standard_user,
    )

    MappingService.create_or_update_mapping_config(
        name="Схема Готовая",
        template=tpl_ready,
        data_source=ds,
        rules_data=[{"template_variable": "full_name", "source_column": "ФИО", "required": True}],
        user=standard_user,
    )
    MappingService.create_or_update_mapping_config(
        name="Схема Архивная",
        template=tpl_v1,
        data_source=ds,
        rules_data=[{"template_variable": "full_name", "source_column": "ФИО", "required": True}],
        user=standard_user,
    )
    MappingService.create_or_update_mapping_config(
        name="Схема Битая",
        template=tpl_ready,
        data_source=ds,
        rules_data=[
            {
                "template_variable": "full_name",
                "source_column": "",
                "default_value": "",
                "required": True,
            }
        ],
        user=standard_user,
    )
    # Zero rules config on a template with non-system variable
    MappingConfig.objects.create(
        name="Схема БезПравил",
        template=tpl_ready,
        data_source=ds,
        created_by=standard_user,
    )

    # Readiness check detects _broken_required_rules even when check_rules=False
    qs_broken = MappingService.list_for_user(standard_user, status_filter="needs_setup")
    broken_obj = next(item for item in qs_broken if item.name == "Схема Битая")
    readiness = MappingValidationService.get_readiness_status(broken_obj, check_rules=False)
    assert readiness.is_valid is False
    assert readiness.action_kind == "fix_rules"

    client.force_login(standard_user)
    list_url = reverse("mapping:list")

    with django_assert_max_num_queries(5):
        res_all = client.get(list_url)
    assert res_all.status_code == 200
    all_html = res_all.content.decode("utf-8")
    assert all(
        name in all_html
        for name in ("Схема Готовая", "Схема Архивная", "Схема Битая", "Схема БезПравил")
    )

    with django_assert_max_num_queries(5):
        res_needs = client.get(f"{list_url}?status=needs_setup")
    assert res_needs.status_code == 200
    needs_html = res_needs.content.decode("utf-8")
    assert "Схема Готовая" not in needs_html
    assert "Схема Архивная" in needs_html
    assert "Схема Битая" in needs_html
    assert "Схема БезПравил" in needs_html

    with django_assert_max_num_queries(5):
        res_ready = client.get(f"{list_url}?status=ready")
    assert res_ready.status_code == 200
    ready_html = res_ready.content.decode("utf-8")
    assert "Схема Готовая" in ready_html
    assert "Схема Архивная" not in ready_html
    assert "Схема Битая" not in ready_html
    assert "Схема БезПравил" not in ready_html

    # Combined status + search filter works
    res_combo = client.get(f"{list_url}?status=needs_setup&q=Битая")
    assert res_combo.status_code == 200
    combo_html = res_combo.content.decode("utf-8")
    assert "Схема Битая" in combo_html
    assert "Схема Архивная" not in combo_html

    # Ensure MappingRule count matches expectation
    assert MappingRule.objects.filter(mapping_config__name="Схема БезПравил").count() == 0
