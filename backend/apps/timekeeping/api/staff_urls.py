from django.urls import path

from . import views

app_name = "staff_attendance"

urlpatterns = [
    path("", views.StaffAttendanceListView.as_view(), name="list"),
    path("exceptions/", views.StaffExceptionListView.as_view(), name="exceptions"),
    path("rejected-events/", views.StaffRejectedEventListView.as_view(), name="rejected-events"),
    path("<int:pk>/", views.StaffSessionDetailView.as_view(), name="detail"),
    path("<int:pk>/review/", views.StaffSessionReviewView.as_view(), name="review"),
    path(
        "<int:pk>/corrections/", views.StaffDirectCorrectionView.as_view(), name="direct-correction"
    ),
    path("corrections/", views.StaffCorrectionListView.as_view(), name="corrections"),
    path("corrections/<int:pk>/", views.StaffCorrectionDetailView.as_view(), name="correction"),
    path(
        "corrections/<int:pk>/approve/",
        views.StaffCorrectionApproveView.as_view(),
        name="correction-approve",
    ),
    path(
        "corrections/<int:pk>/reject/",
        views.StaffCorrectionRejectView.as_view(),
        name="correction-reject",
    ),
]
