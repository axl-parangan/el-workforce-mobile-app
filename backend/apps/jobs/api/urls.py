from django.urls import path

from . import views

app_name = "jobs"

urlpatterns = [
    path("", views.JobListCreateView.as_view(), name="list"),
    path("<int:pk>/", views.JobDetailView.as_view(), name="detail"),
    path("<int:pk>/lead-hand/", views.JobLeadHandView.as_view(), name="lead-hand"),
    path("<int:pk>/assignments/", views.JobAssignmentsView.as_view(), name="assignments"),
    path("<int:pk>/client-changes/", views.JobClientChangesView.as_view(), name="client-changes"),
    path("<int:pk>/notes/", views.JobNotesView.as_view(), name="notes"),
    path("<int:pk>/notes/<int:note_id>/", views.JobNoteDetailView.as_view(), name="note-detail"),
    path("<int:pk>/assignments/self/", views.JobSelfAssignView.as_view(), name="self-assign"),
]
