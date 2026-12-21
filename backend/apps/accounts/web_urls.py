from django.urls import path

from .web import SetPasswordView

app_name = "account_web"

urlpatterns = [
    path("set-password/<str:token>/", SetPasswordView.as_view(), name="set-password"),
]
