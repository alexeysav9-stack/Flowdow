"""Service layer for Document Types and Document Taxonomy."""

from django.db.models import Count, Exists, Prefetch, Q, QuerySet
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import User
from apps.audit.services import AuditService
from apps.core.permissions import (
    DocumentManagementPermissionMixin,
    can_manage_documents,
    require_permission,
)
from apps.data_sources.models import DataSourceStatus
from apps.data_sources.services import DataSourceService
from apps.documents.models import DocumentType
from apps.templates_manager.models import Template, TemplateStatus

__all__ = [
    "DocumentManagementPermissionMixin",
    "DocumentTypeService",
    "can_manage_documents",
]


class DocumentTypeService:
    """Service managing DocumentType taxonomy."""

    @classmethod
    def list_all(cls) -> QuerySet[DocumentType]:
        """Returns all document types with annotated counts and prefetched active template."""
        return (
            DocumentType.objects.annotate(_total_templates_count=Count("templates"))
            .prefetch_related(
                Prefetch(
                    "templates",
                    queryset=Template.objects.filter(status=TemplateStatus.ACTIVE).order_by(
                        "-version"
                    ),
                    to_attr="_prefetched_active_templates",
                )
            )
            .order_by("name")
        )

    @classmethod
    def list_filtered(cls, *, search: str = "") -> QuerySet[DocumentType]:
        """Returns document types optionally filtered by name or description."""
        qs = cls.list_all()
        cleaned = (search or "").strip()
        if cleaned:
            qs = qs.filter(Q(name__icontains=cleaned) | Q(description__icontains=cleaned))
        return qs

    @staticmethod
    def detail_queryset(user: User) -> QuerySet[DocumentType]:
        """Include the next-step hint without an extra query or exposing other operators' data."""
        tables = DataSourceService.list_for_user(user).filter(status=DataSourceStatus.READY)
        return DocumentType.objects.annotate(has_ready_table=Exists(tables))

    @classmethod
    def get_by_id(cls, pk: int) -> DocumentType:
        """Retrieves single document type by primary key."""
        return DocumentType.objects.prefetch_related("templates").get(pk=pk)

    @classmethod
    def create_document_type(
        cls,
        name: str,
        description: str = "",
        user: User | None = None,
    ) -> DocumentType:
        """Creates a new document type."""
        if user is not None:
            require_permission(
                can_manage_documents(user),
                _("У вашей роли недостаточно прав для создания типов документов."),
            )
        doc_type = DocumentType.objects.create(
            name=name.strip(),
            description=description.strip(),
        )
        AuditService.log(
            action="DOCUMENT_TYPE_CREATED",
            resource_type="DocumentType",
            resource_id=str(doc_type.id),
            user=user,
            details={"name": doc_type.name},
        )
        return doc_type

    @classmethod
    def update_document_type(
        cls,
        doc_type: DocumentType,
        name: str,
        description: str = "",
        user: User | None = None,
    ) -> DocumentType:
        """Updates document type metadata."""
        if user is not None:
            require_permission(
                can_manage_documents(user),
                _("У вашей роли недостаточно прав для изменения типов документов."),
            )
        doc_type.name = name.strip()
        doc_type.description = description.strip()
        doc_type.save()

        AuditService.log(
            action="DOCUMENT_TYPE_UPDATED",
            resource_type="DocumentType",
            resource_id=str(doc_type.id),
            user=user,
            details={"name": doc_type.name},
        )
        return doc_type
