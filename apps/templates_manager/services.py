"""Service layer for inspecting, validating, and managing DOCX templates."""

import logging
import os
import re
from dataclasses import dataclass
from typing import Any

import docxtpl
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import File
from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import User
from apps.audit.services import AuditService
from apps.core.archive_security import get_actual_stream_size, validate_docx_archive
from apps.core.permissions import can_manage_documents, require_permission
from apps.core.storage import delete_storage_file, get_storage_ref
from apps.core.template_security import (
    TemplateError,
    TemplateSecurityError,
    inspect_and_validate_docx,
)
from apps.documents.models import DocumentType
from apps.templates_manager.models import Template, TemplateStatus

logger = logging.getLogger(__name__)

# Regex for basic placeholder matching in legacy plain-text helper
PLACEHOLDER_REGEX = re.compile(r"\{\{\s*([^\W\d]\w*)(?:\s*\|[^\}]+)?\s*\}\}")

# Default max file size: 10 MB
MAX_TEMPLATE_FILE_SIZE = getattr(settings, "FLOWDOW_MAX_TEMPLATE_FILE_SIZE", 10 * 1024 * 1024)
MAX_UNCOMPRESSED_RATIO = 100
MAX_TOTAL_UNCOMPRESSED_SIZE = 50 * 1024 * 1024  # 50 MB


class TemplateValidationError(ValidationError):
    """Raised when uploaded template fails validation or security checks."""

    pass


class TemplateActivationConflictError(TemplateValidationError):
    """Raised when active template version changed between preview and confirmation."""

    pass


_UNSET = object()


@dataclass(frozen=True)
class TemplateActivationImpact:
    """Impact analysis shown before publishing a template version."""

    target_template: Template
    current_active: Template | None
    added_variables: tuple[str, ...]
    removed_variables: tuple[str, ...]
    unchanged_variables: tuple[str, ...]
    visible_mappings: tuple[Any, ...]
    hidden_mappings_count: int
    total_affected_count: int
    expected_active_id: int | None


class DocxSecurityValidator:
    """Security validation engine for uploaded DOCX templates."""

    @classmethod
    def validate_file(cls, file_obj: Any, filename: str = "") -> None:
        """Validates file size, extension, ZIP/OOXML structure, zip-bomb bounds, and XML safety."""
        declared_size = getattr(file_obj, "size", None)
        actual_size = get_actual_stream_size(file_obj)
        size = max(actual_size, int(declared_size or 0))

        if size == 0:
            raise TemplateValidationError(_("Загруженный файл пуст."))

        if size > MAX_TEMPLATE_FILE_SIZE:
            max_mb = MAX_TEMPLATE_FILE_SIZE // (1024 * 1024)
            raise TemplateValidationError(
                _("Размер файла превышает максимально допустимый лимит (%(max_mb)d МБ).")
                % {"max_mb": max_mb}
            )

        name_to_check = filename or getattr(file_obj, "name", "")
        if name_to_check:
            clean_name = os.path.basename(name_to_check)
            _root, ext = os.path.splitext(clean_name)
            if ext.lower() != ".docx":
                raise TemplateValidationError(
                    _("Недопустимое расширение файла '%(ext)s'. Разрешены только файлы .docx.")
                    % {"ext": ext}
                )

        validate_docx_archive(
            file_obj,
            max_file_size=MAX_TEMPLATE_FILE_SIZE,
            max_uncompressed_size=MAX_TOTAL_UNCOMPRESSED_SIZE,
            max_decompression_ratio=MAX_UNCOMPRESSED_RATIO,
            error_cls=TemplateValidationError,
        )


class TemplateInspectionService:
    """Discovers and validates template placeholders using docxtpl and strict Jinja2 AST rules."""

    @classmethod
    def extract_variables_from_text(cls, content: str) -> list[str]:
        """Extracts unique placeholder variable names from template text (legacy regex helper)."""
        matches: set[str] = set(PLACEHOLDER_REGEX.findall(content))
        return sorted(matches)

    @classmethod
    def inspect_file(cls, file_source: Any, filename: str = "") -> list[str]:
        """Inspects DOCX template and returns a unique sorted list of discovered variable names.

        Handles Word's internal split XML runs gracefully using docxtpl and enforces the
        unified strict Jinja2 AST allowlist across all rendered DOCX parts.
        """
        # 1. Run structural and archive security validation first
        DocxSecurityValidator.validate_file(file_source, filename=filename)

        # 2. Parse, AST-validate, and extract variables via unified safe Jinja2 engine
        try:
            if hasattr(file_source, "seek"):
                file_source.seek(0)
            doc = docxtpl.DocxTemplate(file_source)
            return inspect_and_validate_docx(doc)
        except TemplateSecurityError as exc:
            logger.warning("Rejected unsafe DOCX template syntax: %s", exc)
            raise TemplateValidationError(str(exc)) from exc
        except TemplateError as exc:
            logger.warning("Rejected invalid DOCX Jinja2 syntax: %s", type(exc).__name__)
            raise TemplateValidationError(
                _("Синтаксическая ошибка в Jinja2-разметке шаблона DOCX.")
            ) from exc
        except Exception as exc:
            logger.exception("Unexpected error during DOCX template inspection")
            raise TemplateValidationError(
                _("Не удалось проверить шаблон DOCX. Проверьте корректность файла.")
            ) from exc
        finally:
            if hasattr(file_source, "seek"):
                file_source.seek(0)


class TemplateService:
    """Service orchestrating Template lifecycle, versioning, and status transitions."""

    @classmethod
    def list_filtered(
        cls,
        *,
        search: str = "",
        status: str = "",
        document_type_id: str = "",
    ) -> QuerySet[Template]:
        """Returns templates optionally filtered by search query, status, or document type."""
        qs = Template.objects.select_related("document_type").order_by("-created_at")
        cleaned_search = (search or "").strip()
        if cleaned_search:
            qs = qs.filter(
                Q(name__icontains=cleaned_search)
                | Q(description__icontains=cleaned_search)
                | Q(document_type__name__icontains=cleaned_search)
            )
        cleaned_status = (status or "").strip()
        if cleaned_status in {
            TemplateStatus.ACTIVE,
            TemplateStatus.DRAFT,
            TemplateStatus.ARCHIVED,
        }:
            qs = qs.filter(status=cleaned_status)
        if document_type_id and str(document_type_id).isdigit():
            qs = qs.filter(document_type_id=int(document_type_id))
        return qs

    @classmethod
    def create_template_from_catalog(
        cls,
        *,
        document_type: DocumentType | None,
        new_document_type_name: str,
        file_obj: Any,
        name: str = "",
        description: str = "",
        status: str = TemplateStatus.ACTIVE,
        user: User | None = None,
        defer_activation_if_exists: bool = False,
    ) -> Template:
        """Creates a template version directly from catalog, creating a DocumentType if needed."""
        from apps.documents.services import DocumentTypeService

        if user is not None:
            require_permission(
                can_manage_documents(user),
                _("У вашей роли недостаточно прав для загрузки шаблонов."),
            )

        with transaction.atomic():
            target_doc_type = document_type
            if target_doc_type is None:
                cleaned_type_name = (new_document_type_name or "").strip()
                if not cleaned_type_name:
                    raise TemplateValidationError(
                        _("Выберите тип документа или укажите название нового типа.")
                    )
                target_doc_type = DocumentTypeService.create_document_type(
                    name=cleaned_type_name,
                    user=user,
                )
            return cls.create_template_version(
                document_type=target_doc_type,
                file_obj=file_obj,
                name=name,
                description=description,
                status=status,
                user=user,
                defer_activation_if_exists=defer_activation_if_exists,
            )

    @classmethod
    def get_next_version(cls, document_type: DocumentType) -> int:
        """Determines the next version number for a document type."""
        latest_version = (
            Template.objects.filter(document_type=document_type)
            .order_by("-version")
            .values_list("version", flat=True)
            .first()
        )
        return (latest_version + 1) if latest_version else 1

    @classmethod
    def create_template_version(
        cls,
        document_type: DocumentType,
        file_obj: Any = None,
        name: str = "",
        description: str = "",
        status: str = TemplateStatus.ACTIVE,
        user: User | None = None,
        defer_activation_if_exists: bool = False,
        **kwargs: Any,
    ) -> Template:
        """Validates, inspects, and creates a new versioned template.

        Locks the parent DocumentType row inside a transaction so concurrent uploads
        cannot compute duplicate version numbers or leave multiple active templates,
        and cleans up Storage objects if the database insert fails.
        """
        if file_obj is None and "uploaded_file" in kwargs:
            file_obj = kwargs["uploaded_file"]
        if user is not None:
            require_permission(
                can_manage_documents(user),
                _("У вашей роли недостаточно прав для загрузки шаблонов."),
            )
        original_name = getattr(file_obj, "name", "template.docx")
        if not name:
            clean_name = os.path.basename(original_name)
            name, _ext = os.path.splitext(clean_name)
            name = name.replace("_", " ").title()

        # 1. Inspect and extract variables before acquiring row locks
        detected_vars = TemplateInspectionService.inspect_file(file_obj, filename=original_name)

        created_file_ref: tuple[Any, str] = (None, "")
        try:
            with transaction.atomic():
                locked_doc_type = DocumentType.objects.select_for_update().get(pk=document_type.pk)
                next_version = cls.get_next_version(locked_doc_type)

                effective_status = status
                if (
                    defer_activation_if_exists
                    and status == TemplateStatus.ACTIVE
                    and Template.objects.filter(
                        document_type=locked_doc_type, status=TemplateStatus.ACTIVE
                    ).exists()
                ):
                    effective_status = TemplateStatus.DRAFT
                elif effective_status == TemplateStatus.ACTIVE:
                    # Archive previous active versions when publishing immediately
                    Template.objects.filter(
                        document_type=locked_doc_type, status=TemplateStatus.ACTIVE
                    ).update(status=TemplateStatus.ARCHIVED)

                if hasattr(file_obj, "seek"):
                    file_obj.seek(0)

                upload_filename = os.path.basename(original_name) or "template.docx"
                file_to_save = (
                    file_obj if isinstance(file_obj, File) else File(file_obj, name=upload_filename)
                )

                template = Template(
                    document_type=locked_doc_type,
                    name=name,
                    version=next_version,
                    status=effective_status,
                    description=description,
                    detected_variables=detected_vars,
                )
                # Persist file to Storage and record its ref BEFORE DB INSERT so any IntegrityError cleans it up.
                template.file.save(upload_filename, file_to_save, save=False)
                created_file_ref = get_storage_ref(template.file)
                template.save()

                AuditService.log(
                    action="TEMPLATE_UPLOADED",
                    resource_type="Template",
                    resource_id=str(template.id),
                    user=user,
                    details={
                        "document_type_id": locked_doc_type.id,
                        "document_type_name": locked_doc_type.name,
                        "version": template.version,
                        "variables_count": len(detected_vars),
                        "variables": detected_vars,
                    },
                )

                return template
        except Exception:
            delete_storage_file(*created_file_ref)
            raise

    @classmethod
    def build_activation_impact(
        cls,
        template: Template,
        *,
        user: Any,
        previous_template: Template | None | object = _UNSET,
    ) -> TemplateActivationImpact:
        """Computes variable differences and RBAC-scoped affected mapping schemas."""
        from apps.mapping.services import MappingService

        if previous_template is _UNSET:
            current_active = (
                Template.objects.filter(
                    document_type_id=template.document_type_id,
                    status=TemplateStatus.ACTIVE,
                )
                .exclude(pk=template.pk)
                .order_by("-version")
                .first()
            )
        else:
            current_active = previous_template  # type: ignore[assignment]

        old_vars = list(current_active.detected_variables or []) if current_active else []
        new_vars = list(template.detected_variables or [])
        old_set = set(old_vars)
        new_set = set(new_vars)

        added = tuple(v for v in new_vars if v not in old_set)
        removed = tuple(v for v in old_vars if v not in new_set)
        unchanged = tuple(v for v in new_vars if v in old_set)

        visible_mappings, hidden_count, total_count = MappingService.inspect_template_dependents(
            current_active, user=user
        )
        return TemplateActivationImpact(
            target_template=template,
            current_active=current_active,
            added_variables=added,
            removed_variables=removed,
            unchanged_variables=unchanged,
            visible_mappings=tuple(visible_mappings),
            hidden_mappings_count=hidden_count,
            total_affected_count=total_count,
            expected_active_id=current_active.pk if current_active else None,
        )

    @classmethod
    def activate_template(
        cls,
        template: Template,
        user: User | None = None,
        *,
        expected_active_id: int | None | object = _UNSET,
    ) -> Template:
        """Activates template and archives any other active versions under row-level lock."""
        if user is not None:
            require_permission(
                can_manage_documents(user),
                _("У вашей роли недостаточно прав для активации шаблонов."),
            )
        with transaction.atomic():
            DocumentType.objects.select_for_update().get(pk=template.document_type_id)
            locked_template = Template.objects.select_for_update().get(pk=template.pk)

            if expected_active_id is not _UNSET:
                actual_active_id = (
                    Template.objects.filter(
                        document_type_id=locked_template.document_type_id,
                        status=TemplateStatus.ACTIVE,
                    )
                    .exclude(id=locked_template.id)
                    .values_list("id", flat=True)
                    .first()
                )
                if actual_active_id != expected_active_id:
                    raise TemplateActivationConflictError(
                        _(
                            "Активная версия шаблона изменилась во время просмотра. Проверьте актуальные изменения и подтвердите публикацию заново."
                        )
                    )

            Template.objects.filter(
                document_type_id=locked_template.document_type_id,
                status=TemplateStatus.ACTIVE,
            ).exclude(id=locked_template.id).update(status=TemplateStatus.ARCHIVED)

            locked_template.status = TemplateStatus.ACTIVE
            locked_template.save(update_fields=["status", "updated_at"])

            template.status = locked_template.status
            template.updated_at = locked_template.updated_at

            AuditService.log(
                action="TEMPLATE_ACTIVATED",
                resource_type="Template",
                resource_id=str(locked_template.id),
                user=user,
                details={
                    "document_type_id": locked_template.document_type_id,
                    "version": locked_template.version,
                },
            )
            return locked_template

    @classmethod
    def archive_template(cls, template: Template, user: User | None = None) -> Template:
        """Transitions template to archived status under consistent row-level lock."""
        if user is not None:
            require_permission(
                can_manage_documents(user),
                _("У вашей роли недостаточно прав для архивации шаблонов."),
            )
        with transaction.atomic():
            DocumentType.objects.select_for_update().get(pk=template.document_type_id)
            locked_template = Template.objects.select_for_update().get(pk=template.pk)
            locked_template.status = TemplateStatus.ARCHIVED
            locked_template.save(update_fields=["status", "updated_at"])

            template.status = locked_template.status
            template.updated_at = locked_template.updated_at

            AuditService.log(
                action="TEMPLATE_ARCHIVED",
                resource_type="Template",
                resource_id=str(locked_template.id),
                user=user,
                details={
                    "document_type_id": locked_template.document_type_id,
                    "version": locked_template.version,
                },
            )
            return locked_template
