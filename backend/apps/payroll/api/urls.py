from django.urls import path

from . import views

app_name = "payroll"

urlpatterns = [
    path("periods/", views.PeriodListView.as_view(), name="periods"),
    path("preview/", views.PreviewView.as_view(), name="preview"),
    path("signoffs/", views.SignOffListCreateView.as_view(), name="signoffs"),
    path("signoffs/<int:pk>/revoke/", views.SignOffRevokeView.as_view(), name="signoff-revoke"),
    path("runs/", views.RunListCreateView.as_view(), name="runs"),
    path("runs/<int:pk>/", views.RunDetailView.as_view(), name="run-detail"),
    path("runs/<int:pk>/regenerate/", views.RegenerateView.as_view(), name="run-regenerate"),
    path("runs/<int:pk>/approve/", views.ApproveView.as_view(), name="run-approve"),
    path("runs/<int:pk>/mark-paid/", views.MarkPaidView.as_view(), name="run-mark-paid"),
    path("runs/<int:pk>/cancel/", views.CancelView.as_view(), name="run-cancel"),
    path("runs/<int:pk>/reopen/", views.ReopenView.as_view(), name="run-reopen"),
    path("runs/<int:pk>/export/", views.ExportView.as_view(), name="run-export"),
]
