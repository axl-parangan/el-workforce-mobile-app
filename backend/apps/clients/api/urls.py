from django.urls import path

from . import views

app_name = "clients"

urlpatterns = [
    path("", views.ClientListCreateView.as_view(), name="list"),
    path("<int:pk>/", views.ClientDetailView.as_view(), name="detail"),
    path(
        "<int:pk>/client-managers/",
        views.ClientManagerListCreateView.as_view(),
        name="client-managers",
    ),
]
