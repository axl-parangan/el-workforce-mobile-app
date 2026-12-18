from django.urls import path, register_converter

from . import views


class IsoDate:
    regex = r"\d{4}-\d{2}-\d{2}"

    def to_python(self, value: str):
        from datetime import date

        try:
            return date.fromisoformat(value)
        except ValueError:
            raise ValueError from None

    def to_url(self, value) -> str:
        return value.isoformat() if hasattr(value, "isoformat") else str(value)


register_converter(IsoDate, "isodate")

app_name = "invoicing"

urlpatterns = [
    path("periods/", views.PeriodListView.as_view(), name="periods"),
    path("periods/<isodate:period_start>/", views.PeriodBillingView.as_view(), name="period"),
    path("invoices/", views.InvoiceListView.as_view(), name="invoices"),
    path("invoices/<int:pk>/", views.InvoiceDetailView.as_view(), name="invoice-detail"),
    path("invoices/<int:pk>/refresh/", views.InvoiceRefreshView.as_view(), name="invoice-refresh"),
    path("invoices/<int:pk>/issue/", views.InvoiceIssueView.as_view(), name="invoice-issue"),
    path("invoices/<int:pk>/credit/", views.InvoiceCreditView.as_view(), name="invoice-credit"),
    path("invoices/<int:pk>/export/", views.InvoiceExportView.as_view(), name="invoice-export"),
    path("drafts/", views.DraftCreateView.as_view(), name="drafts"),
]
