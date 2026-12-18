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


class InvoicePayrollNotApprovedError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "invoice_payroll_not_approved"


class InvoiceBlockedError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "invoice_blocked"


class InvoiceDraftStaleError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "invoice_draft_stale"


class InvoiceSessionAlreadyBilledError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "invoice_session_already_billed"


class CorrectionInvoiceLockedError(ApplicationError):
    """A Client Manager change refused because an issued invoice locks the session (I8)."""

    status_code = status.HTTP_409_CONFLICT
    default_code = "correction_invoice_locked"


class JobHasIssuedInvoiceError(ApplicationError):
    """A job's client or kind change refused because an issued invoice has lines of the job."""

    status_code = status.HTTP_409_CONFLICT
    default_code = "job_has_issued_invoice"


class InvoiceNotIssuedError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "invoice_not_issued"


class InvoiceAlreadyCreditedError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "invoice_already_credited"
