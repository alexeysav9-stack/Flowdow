"""URL routing for templates manager module."""

from django.urls import path

from apps.templates_manager.editor_views import (
    EditorBlankView,
    EditorFieldNameView,
    EditorFieldsView,
    EditorTablesView,
    EditorView,
)
from apps.templates_manager.views import (
    GlobalTemplateUploadView,
    TemplateActivateView,
    TemplateArchiveView,
    TemplateDownloadView,
    TemplateListView,
)

app_name = "templates_manager"

urlpatterns = [
    path("", TemplateListView.as_view(), name="list"),
    path("editor/", EditorView.as_view(), name="editor"),
    path("<int:pk>/edit/", EditorView.as_view(), name="edit"),
    path("editor/blank.docx", EditorBlankView.as_view(), name="blank"),
    path("editor/tables/", EditorTablesView.as_view(), name="tables"),
    path("editor/fields/<int:pk>/", EditorFieldsView.as_view(), name="fields"),
    path("editor/field-name/", EditorFieldNameView.as_view(), name="field_name"),
    path("upload/", GlobalTemplateUploadView.as_view(), name="upload"),
    path("<int:pk>/activate/", TemplateActivateView.as_view(), name="activate"),
    path("<int:pk>/archive/", TemplateArchiveView.as_view(), name="archive"),
    path("<int:pk>/download/", TemplateDownloadView.as_view(), name="download"),
]
