"""URL routing for the Mapping application."""

from django.urls import path

from apps.mapping.views import (
    MappingCreateView,
    MappingDeleteView,
    MappingDetailView,
    MappingEditView,
    MappingListView,
    MappingPreviewRulesView,
)

app_name = "mapping"

urlpatterns = [
    path("", MappingListView.as_view(), name="list"),
    path("create/", MappingCreateView.as_view(), name="create"),
    path("preview-rules/", MappingPreviewRulesView.as_view(), name="preview_rules"),
    path("<int:pk>/", MappingDetailView.as_view(), name="detail"),
    path("<int:pk>/edit/", MappingEditView.as_view(), name="edit"),
    path("<int:pk>/delete/", MappingDeleteView.as_view(), name="delete"),
]
