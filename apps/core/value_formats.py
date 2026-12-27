"""Display formats shared by Excel import and document substitution."""

import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Any

from django.db import models
from django.utils.translation import gettext_lazy as _


class ValueFormat(models.TextChoices):
    SOURCE = "source", _("Как в таблице")
    DATE = "date", _("Дата (22.12.2026)")
    ISO = "iso", _("Дата (2026-12-22)")
    DECIMAL = "decimal", _("Число (1234,50)")
    GROUPED = "grouped", _("Сумма (1 234,50)")
    CODE = "code", _("Код (00123)")


def fixed_number(number: Decimal, places: int, grouped: bool) -> str:
    rounded = round_half_up(number, places)
    return (
        format(rounded, f"{',' if grouped else ''}.{places}f").replace(",", " ").replace(".", ",")
    )


def round_half_up(number: Decimal, places: int) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = max(28, number.adjusted() + places + 2)
        return number.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def excel_display(value: Any, mask: str) -> str | None:
    """Return None for unsupported masks to retain the normal import fallback."""
    mask = mask.lower().replace("\\.", ".").replace("\\ ", " ")
    mask = re.sub(r"^\[\$-[\da-f]+\]", "", mask)
    if isinstance(value, date):
        match = re.fullmatch(r"(dd?|дд?)\.(mm?|мм?)\.(yyyy|гггг|yy|гг)( hh?:mm(:ss)?)?", mask)
        if match:
            day, month, year, clock, seconds = match.groups()
            result = f"{value.day:0{len(day)}}.{value.month:0{len(month)}}.{value.year:04}"
            if len(year) == 2:
                result = result[:-4] + result[-2:]
            if clock:
                result += value.strftime(" %H:%M:%S" if seconds else " %H:%M")
            return result
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        return None
    if re.fullmatch(r"0{2,64}", mask) and int(value) == value:
        return ("-" if value < 0 else "") + str(abs(int(value))).zfill(len(mask))
    match = re.fullmatch(r"(#(?:,| )##)?0(?:[.,](0{1,15}))?", mask)
    if match and mask != "0":
        return fixed_number(Decimal(str(value)), len(match[2] or ""), bool(match[1]))
    return None


def format_variable(value: str, kind: str) -> str:
    if kind == ValueFormat.SOURCE:
        return value
    if kind in (ValueFormat.DATE, ValueFormat.ISO):
        date_part = re.sub(r"[ T]\d{1,2}:\d{2}(:\d{2})?$", "", value)
        for pattern in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%d.%m.%y"):
            try:
                parsed = datetime.strptime(date_part, pattern)
            except ValueError:
                continue
            return parsed.strftime("%d.%m.%Y" if kind == ValueFormat.DATE else "%Y-%m-%d")
    if kind == ValueFormat.CODE and re.fullmatch(r"[0-9]+", value):
        return value.zfill(5)
    if kind in (ValueFormat.DECIMAL, ValueFormat.GROUPED):
        clean = value.replace("\xa0", " ").replace("\u202f", " ")
        if len(clean) <= 128 and re.fullmatch(
            r"[+-]?(?:\d+|\d{1,3}(?: \d{3})+)(?:[.,]\d+)?", clean
        ):
            number = Decimal(clean.replace(" ", "").replace(",", "."))
            return fixed_number(number, 2, kind == ValueFormat.GROUPED)
    raise ValueError("Incompatible value format")
