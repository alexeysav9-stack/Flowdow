"""URL routing for the Generation application."""

from django.urls import path

from apps.generation.views import (
    GeneratedDocumentDownloadView,
    GenerationBatchDownloadView,
    GenerationDetailView,
    GenerationHistoryView,
    GenerationRestoreView,
    GenerationStatusView,
)
from apps.generation.wizard_views import GenerationWizardPreflightView, GenerationWizardView

app_name = "generation"

urlpatterns = [
    path("", GenerationHistoryView.as_view(), name="history"),
    path("list/", GenerationHistoryView.as_view(), name="list"),
    path("wizard/", GenerationWizardView.as_view(), name="wizard"),
    path("wizard/trial/", GenerationWizardPreflightView.as_view(trial=True), name="wizard_trial"),
    path("wizard/preflight/", GenerationWizardPreflightView.as_view(), name="wizard_preflight"),
    path("<int:pk>/", GenerationDetailView.as_view(), name="detail"),
    path("<int:pk>/status/", GenerationStatusView.as_view(), name="status"),
    path("<int:pk>/restore/", GenerationRestoreView.as_view(), name="restore"),
    path("<int:pk>/download/", GenerationBatchDownloadView.as_view(), name="download_zip"),
    path(
        "document/<int:pk>/download/",
        GeneratedDocumentDownloadView.as_view(),
        name="download_doc",
    ),
]
