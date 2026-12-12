"""Handle both wizard protocols and resolve accepted requests before touching a draft."""

from typing import Any

from django.contrib.sessions.backends.base import SessionBase
from django.utils.translation import gettext as _

from apps.generation.async_services import BatchLaunchService
from apps.generation.inputs import GenerationValidationError
from apps.generation.models import BatchStatus, GenerationBatch
from apps.generation.selection_services import WizardSelection, get_legacy_launch_records
from apps.generation.services import DocumentGenerationService
from apps.mapping.models import MappingConfig


def update_draft(
    session: SessionBase,
    mapping: MappingConfig,
    draft_id: str,
    fields: dict[str, Any],
    checked_ids: list[str],
) -> WizardSelection:
    selection = WizardSelection(session, mapping, draft_id)
    valid_ids = None
    if fields["action"] == "exclude_invalid":
        effective = selection.resolve_effective_selection(
            page_token=fields["page_token"], checked_ids=checked_ids
        )
        valid_ids = (
            DocumentGenerationService.validate_selected_records(mapping, effective).valid_record_ids
            if effective
            else ()
        )
    selection.update(
        page_token=fields["page_token"],
        search=fields["search"],
        target_page=fields["target_page"],
        action=fields["action"],
        checked_ids=checked_ids,
        valid_ids=valid_ids,
    )
    return selection


def confirm_launch(
    session: SessionBase,
    mapping: MappingConfig,
    user: Any,
    checked_ids: list[str],
    *,
    draft_id: str | None,
    fields: dict[str, Any],
) -> GenerationBatch:
    raw_intent = fields.get("intent_token", "")
    page_token = fields.get("page_token", "")
    confirm_partial = bool(fields.get("confirm_partial"))
    select_all = bool(fields.get("select_all"))
    revision = 0
    if draft_id is not None:
        if not draft_id:
            raise GenerationValidationError(
                _("Страница выбора устарела. Проверьте текущий выбор и повторите действие.")
            )
        raw_intent, revision = WizardSelection.page_intent(page_token, raw_intent)
    intent_id, expected = BatchLaunchService.read_intent(
        raw_intent,
        user_id=user.pk,
        mapping_id=mapping.pk,
        draft_id=draft_id or "",
        revision=revision,
    )
    fingerprint = BatchLaunchService.build_request_fingerprint(
        user_id=user.pk,
        mapping_id=mapping.pk,
        draft_id=draft_id or "",
        page_token=page_token,
        checked_ids=checked_ids,
        confirm_partial=confirm_partial,
        select_all=select_all,
    )
    existing = BatchLaunchService.find_existing_by_intent(
        intent_id=intent_id,
        user_id=user.pk,
        mapping_id=mapping.pk,
        request_fingerprint=fingerprint,
    )
    if existing is not None:
        return existing
    selection = None
    if draft_id is not None:
        selection = update_draft(session, mapping, draft_id, fields, checked_ids)
        records = selection.records_for_launch()
    else:
        records = get_legacy_launch_records(mapping, checked_ids, select_all=select_all)
    try:
        claim = BatchLaunchService.launch_with_intent(
            mapping_config=mapping,
            data_records=records,
            user=user,
            intent_id=intent_id,
            request_fingerprint=fingerprint,
            expected_digest=expected,
            allow_partial=selection is None or confirm_partial,
        )
    except GenerationValidationError:
        if intent_id and GenerationBatch.objects.filter(launch_intent=intent_id).exists():
            # Another concurrent request already claimed this intent and owns the session draft.
            session.modified = False
        raise
    batch = claim.batch
    if not claim.created:
        # A concurrent request already saved the authoritative session.
        session.modified = False
    elif selection and (
        (batch.status == BatchStatus.COMPLETED and not batch.failed_records)
        or (batch.status in (BatchStatus.PENDING, BatchStatus.PROCESSING) and not confirm_partial)
    ):
        selection.finish()
    return batch
