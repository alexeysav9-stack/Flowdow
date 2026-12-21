"""Provide the editor with field names only and save through the normal template lifecycle."""

from io import BytesIO
from typing import Any
from urllib.parse import urlencode

from django.db.models import QuerySet
from django.urls import reverse
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from docx import Document
from docx.oxml.ns import qn
from docx.shared import Mm, Pt

from apps.accounts.models import User
from apps.data_sources.models import DataSource, DataSourceStatus
from apps.data_sources.services import DataSourceService
from apps.mapping.services import get_system_variables
from apps.mapping.variables import column_fields
from apps.templates_manager.models import Template, TemplateStatus
from apps.templates_manager.services import TemplateService


def blank_document() -> bytes:
    """Start with an A4 sheet and a single editable paragraph."""
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Mm(210), Mm(297)
    section.left_margin, section.right_margin = Mm(25), Mm(20)
    section.top_margin = section.bottom_margin = Mm(20)
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = "Times New Roman", Pt(14)
    lang_code = "ru-RU" if (get_language() or "").startswith("ru") else "en-US"
    rpr = normal.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is not None:
        rfonts.set(qn("w:cs"), "Times New Roman")
    for language in doc.styles.element.findall(".//" + qn("w:lang")):
        language.set(qn("w:val"), lang_code)
        language.set(qn("w:bidi"), lang_code)
    doc.add_paragraph()
    output = BytesIO()
    doc.save(output)
    return output.getvalue()


def ready_tables(user: User) -> QuerySet[DataSource]:
    return DataSourceService.list_for_user(user).filter(status=DataSourceStatus.READY)


def table_variables(table: DataSource) -> dict[str, str]:
    return column_fields(table.headers, set(get_system_variables()))


def system_variables() -> dict[str, str]:
    labels = {
        "current_date": _("Дата документа"),
        "current_date_iso": _("Дата в формате ISO"),
        "current_datetime": _("Дата и время"),
        "current_datetime_iso": _("Дата и время в формате ISO"),
        "current_year": _("Год"),
        "current_month": _("Месяц"),
        "current_day": _("День месяца"),
        "system_platform": _("Название приложения"),
    }
    return {name: labels.get(name, name) for name in get_system_variables()}


def save_edited_template(user: User, data: dict[str, Any]) -> tuple[Template, str]:
    template = TemplateService.create_template_from_catalog(
        document_type=data["document_type"],
        new_document_type_name=data["new_document_type_name"],
        file_obj=data["file"],
        name=data["name"],
        description=data["description"],
        status=data["status"],
        user=user,
        defer_activation_if_exists=True,
    )
    target = reverse("documents:detail", args=[template.document_type_id])
    if data["status"] == TemplateStatus.ACTIVE:
        if data["data_source"] and template.detected_variables:
            selection = {"template_id": template.pk, "data_source_id": data["data_source"].pk}
            target = f"{reverse('mapping:create')}?{urlencode(selection)}"
        if template.status == TemplateStatus.DRAFT:
            confirm = reverse("templates_manager:activate", args=[template.pk])
            target = f"{confirm}?{urlencode({'next': target})}"
    return template, target
