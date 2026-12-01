from django.urls import path

from . import views

app_name = "client_managers"

urlpatterns = [
    path("<int:pk>/", views.ClientManagerDetailView.as_view(), name="detail"),
]
