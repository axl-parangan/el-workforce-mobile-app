from django.urls import path

from . import user_views as views

app_name = "account_admin"

urlpatterns = [
    path("users/", views.UserListCreateView.as_view(), name="users"),
    path("users/<int:pk>/resend-invite/", views.ResendInviteView.as_view(), name="resend-invite"),
    path(
        "users/<int:pk>/password-reset/", views.PasswordResetView.as_view(), name="password-reset"
    ),
    path("users/<int:pk>/deactivate/", views.DeactivateView.as_view(), name="deactivate"),
    path("users/<int:pk>/reactivate/", views.ReactivateView.as_view(), name="reactivate"),
    path(
        "employees-without-login/",
        views.EmployeesWithoutLoginView.as_view(),
        name="employees-without-login",
    ),
]
