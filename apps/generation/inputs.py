"""Generation input types and service exceptions."""

from collections.abc import Iterator
from dataclasses import dataclass
from itertools import batched

from django.utils.translation import gettext_lazy as _

from apps.data_sources.models import DataRecord, DataSource


class GenerationError(Exception):
    """Raised when document generation fails."""

    pass


class GenerationValidationError(Exception):
    """Raised when pre-generation validation fails."""

    pass


@dataclass(frozen=True)
class SelectedDataRecords:
    """An exact, source-scoped selection ordered by source row number."""

    source: DataSource
    ordered_ids: tuple[int, ...]

    def count(self) -> int:
        return len(self.ordered_ids)

    def __iter__(self) -> Iterator[DataRecord]:
        return self.iterator(chunk_size=500)

    def iterator(self, *, chunk_size: int) -> Iterator[DataRecord]:
        for ids in batched(self.ordered_ids, chunk_size):
            records = list(self.source.records.filter(pk__in=ids).order_by("row_number"))
            if len(records) != len(ids):
                raise GenerationValidationError(
                    _(
                        "Часть выбранных записей больше недоступна. Проверьте выбор и повторите запуск."
                    )
                )
            yield from records
