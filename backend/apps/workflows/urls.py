from django.urls import path

from .api import JobClientView

app_name = "workflows"

# Mounted under ``jobs/`` in config/urls.py, next to the jobs API.
urlpatterns = [
    path("<int:pk>/client/", JobClientView.as_view(), name="job-client"),
]
