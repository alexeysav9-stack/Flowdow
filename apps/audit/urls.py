"""URL routing for audit log inspection and export."""

from django.urls import path

from apps.audit.views import AuditLogExportView, AuditLogListView

app_name = "audit"

urlpatterns = [
    path("", AuditLogListView.as_view(), name="list"),
    path("export/", AuditLogExportView.as_view(), name="export"),
]
