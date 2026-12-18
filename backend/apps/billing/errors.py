"""Billing business-rule errors (ADR 015). Codes are stable and shown to clients."""

from rest_framework import status

from common.exceptions import ApplicationError


class InvoiceNoClientManagerError(ApplicationError):
    status_code = status.HTTP_400_BAD_REQUEST
    default_code = "invoice_no_client_manager"


class InvoiceManagerInvalidError(ApplicationError):
    status_code = status.HTTP_400_BAD_REQUEST
    default_code = "invoice_manager_invalid"


class InvoiceNothingToBillError(ApplicationError):
    status_code = status.HTTP_400_BAD_REQUEST
    default_code = "invoice_nothing_to_bill"


class InvoiceExistsError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "invoice_exists"


class InvoiceNotDraftError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "invoice_not_draft"
