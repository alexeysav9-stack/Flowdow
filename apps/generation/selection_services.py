"""Server-side record selection for the batch generation wizard."""

from collections.abc import Iterable
from typing import Any
from uuid import uuid4

from django.contrib.sessions.backends.base import SessionBase
from django.core import signing
from django.db.models import QuerySet
from django.utils.translation import gettext_lazy as _

from apps.core.pagination import paginate_queryset
from apps.data_sources.models import DataRecord
from apps.data_sources.services import DataSourceService
from apps.generation.services import GenerationValidationError, SelectedDataRecords
from apps.mapping.models import MappingConfig

SESSION_KEY = "generation_drafts"
PAGE_TOKEN_SALT = "generation.wizard.page"
MAX_DRAFTS_PER_SESSION = 8


class WizardSelection:
    """Stores a separate selection for each open wizard and verifies the page being edited."""

    def __init__(
        self,
        session: SessionBase,
        mapping: MappingConfig,
        draft_id: str | None = None,
        *,
        initial_selected: Iterable[int] | None = None,
        restore_context: dict[str, Any] | None = None,
    ) -> None:
        self.session = session
        self.source = mapping.data_source
        self.drafts = session.get(SESSION_KEY, {})
        self.draft_id = draft_id or uuid4().hex
        if draft_id is None:
            initial_ids = sorted({int(pk) for pk in initial_selected}) if initial_selected else []
            self.state = {
                "mapping_id": mapping.pk,
                "source_id": self.source.pk,
                "selected": initial_ids,
                "search": "",
                "page": 1,
                "revision": 0,
            }
            if restore_context:
                self.state["restore_context"] = restore_context
            self.save()
        else:
            self.state = self.drafts.get(draft_id)
            if (
                self.state is None
                or self.state["mapping_id"] != mapping.pk
                or self.state["source_id"] != self.source.pk
            ):
                raise GenerationValidationError(
                    _("Этот выбор больше недоступен. Проверьте схему и выберите записи заново.")
                )

    @property
    def restore_context(self) -> dict[str, Any] | None:
        raw = self.state.get("restore_context")
        return raw if isinstance(raw, dict) else None

    def save(self) -> None:
        self.drafts.pop(self.draft_id, None)
        self.drafts[self.draft_id] = self.state
        self.session[SESSION_KEY] = dict(list(self.drafts.items())[-MAX_DRAFTS_PER_SESSION:])

    def finish(self) -> None:
        self.drafts.pop(self.draft_id, None)
        self.session[SESSION_KEY] = self.drafts

    def page_context(self, intent_token: str = "") -> dict:
        search = self.state["search"]
        selected = set(self.state["selected"])
        source_records = self.source.records.order_by("row_number")
        if search:
            matches = DataSourceService.matching_record_ids(self.source, search)
            page = paginate_queryset(matches, page_number=self.state["page"])
            page_records = list(source_records.filter(pk__in=page.object_list))
            hidden_count = len(selected.difference(matches))
        else:
            page = paginate_queryset(source_records, page_number=self.state["page"])
            page_records = list(page.object_list)
            hidden_count = 0

        page_ids = [record.pk for record in page_records]
        selected_on_page = len(selected.intersection(page_ids))
        return {
            "record_page": page,
            "records": page_records,
            "search_query": search,
            "selected_ids": selected,
            "selected_count": len(selected),
            "selected_on_page": selected_on_page,
            "selected_off_page": len(selected) - selected_on_page,
            "hidden_by_filter_count": hidden_count,
            "page_token": signing.dumps(
                [self.draft_id, self.state["revision"], page_ids, intent_token],
                salt=PAGE_TOKEN_SALT,
                compress=True,
            ),
            "draft_id": self.draft_id,
        }

    @staticmethod
    def page_intent(page_token: str, supplied: str) -> tuple[str, int]:
        """Bind even clients omitting the separate intent field to this signed preview."""
        try:
            _draft, revision, _ids, embedded = signing.loads(page_token, salt=PAGE_TOKEN_SALT)
        except (signing.BadSignature, ValueError) as exc:
            raise GenerationValidationError(
                _("Страница выбора устарела. Проверьте текущий выбор и повторите действие.")
            ) from exc
        if supplied and supplied != embedded:
            raise GenerationValidationError(
                _("Параметры запуска не совпадают с текущей формой. Обновите страницу.")
            )
        return embedded, revision

    def _resolve_page_selection(
        self, *, page_token: str, checked_ids: Iterable[str]
    ) -> tuple[int, set[int]]:
        """Verifies signed page token and merges current-page checkboxes with off-page state."""
        try:
            draft_id, revision, page_ids, _intent = signing.loads(page_token, salt=PAGE_TOKEN_SALT)
        except (signing.BadSignature, ValueError):
            draft_id, revision, page_ids = None, None, []
        if draft_id != self.draft_id or revision != self.state["revision"]:
            raise GenerationValidationError(
                _("Страница выбора устарела. Проверьте текущий выбор и повторите действие.")
            )

        checked = set(checked_ids)
        page_ids_by_value = {str(pk): pk for pk in page_ids}
        if not checked.issubset(page_ids_by_value):
            raise GenerationValidationError(
                _("На странице есть недоступные записи. Проверьте текущий выбор.")
            )
        selected = set(self.state["selected"]).difference(page_ids)
        selected.update(page_ids_by_value[value] for value in checked)
        return revision, selected

    def _ordered_records(
        self, selected: set[int], *, prune_missing: bool = False
    ) -> SelectedDataRecords:
        """Orders selected IDs by source row number and verifies none were deleted."""
        source_ids = self.source.records.order_by("row_number").values_list("pk", flat=True)
        ordered_ids = tuple(pk for pk in source_ids.iterator(chunk_size=500) if pk in selected)
        if len(ordered_ids) != len(selected):
            if prune_missing:
                self.state["selected"] = sorted(ordered_ids)
                self.save()
            raise GenerationValidationError(
                _("Часть выбранных записей больше недоступна. Проверьте выбор и повторите запуск.")
            )
        return SelectedDataRecords(self.source, ordered_ids)

    def update(
        self,
        *,
        page_token: str,
        checked_ids: Iterable[str],
        action: str,
        search: str,
        target_page: int | None,
        valid_ids: Iterable[int] | None = None,
    ) -> None:
        revision, selected = self._resolve_page_selection(
            page_token=page_token, checked_ids=checked_ids
        )

        if action in {"search", "reset_search"}:
            self.state.update(search=search if action == "search" else "", page=1)
        elif target_page is not None:
            self.state["page"] = target_page
        elif action == "select_matches":
            selected = set(DataSourceService.matching_record_ids(self.source, self.state["search"]))
        elif action == "select_all":
            selected = set(DataSourceService.matching_record_ids(self.source, ""))
        elif action == "exclude_invalid" and valid_ids is not None:
            selected = selected.intersection(valid_ids)
        elif action == "clear":
            selected.clear()

        self.state.update(selected=sorted(selected), revision=revision + 1)
        self.save()

    def resolve_effective_selection(
        self,
        *,
        page_token: str,
        checked_ids: Iterable[str],
    ) -> SelectedDataRecords | None:
        """Computes current effective selection without mutating session draft or revision."""
        _revision, selected = self._resolve_page_selection(
            page_token=page_token, checked_ids=checked_ids
        )
        if not selected:
            return None
        return self._ordered_records(selected, prune_missing=False)

    def records_for_launch(self) -> SelectedDataRecords:
        selected = set(self.state["selected"])
        if not selected:
            raise GenerationValidationError(_("Не выбрано ни одной строки данных для генерации."))
        return self._ordered_records(selected, prune_missing=True)


def get_legacy_launch_records(
    mapping: MappingConfig, record_ids: Iterable[str], *, select_all: bool
) -> QuerySet[DataRecord] | SelectedDataRecords:
    """An explicit selection must never silently shrink before acceptance."""
    records = mapping.data_source.records.order_by("row_number")
    if select_all:
        return records
    values = list(record_ids)
    if not values:
        raise GenerationValidationError(_("Не выбрано ни одной строки данных для генерации."))
    parsed = {
        int(value)
        for value in values
        if value.isascii() and value.isdigit() and len(value) <= 19 and 0 < int(value) <= 2**63 - 1
    }
    ordered = tuple(pk for pk in records.values_list("pk", flat=True).iterator() if pk in parsed)
    if len(ordered) != len(values):
        raise GenerationValidationError(
            _("Часть выбранных записей больше недоступна. Проверьте выбор и повторите запуск.")
        )
    return SelectedDataRecords(mapping.data_source, ordered)
