"""API error envelope: every error response is ``{"error": {"code", "message", "details"}}``."""

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.http import Http404
from rest_framework import exceptions
from rest_framework.views import exception_handler


class Conflict(exceptions.APIException):
    status_code = 409
    default_code = "conflict"
    default_detail = "The request conflicts with the current state of the resource."


class FeatureNotAvailable(Conflict):
    """409 ``feature_not_available``: the workspace's plan doesn't include the feature. Pass a
    message naming the feature; plan limits use ``apps.billing.entitlements.QuotaExceeded``."""

    default_code = "feature_not_available"
    default_detail = "Your plan does not include this feature. Upgrade your plan to use it."


class EmailNotVerified(exceptions.PermissionDenied):
    """403 ``email_not_verified``, raised by ``common.email_verification``."""

    default_code = "email_not_verified"
    default_detail = (
        "Confirm your email address to do this. Open the link we emailed you, or ask for a new one."
    )


class UpstreamUnavailable(exceptions.APIException):
    status_code = 503
    default_code = "upstream_unavailable"
    default_detail = "A required upstream service is unavailable. Try again shortly."


def api_exception_handler(exc, context):
    if isinstance(exc, Http404):
        exc = exceptions.NotFound()
    elif isinstance(exc, DjangoPermissionDenied):
        exc = exceptions.PermissionDenied()

    response = exception_handler(exc, context)
    if response is None:
        return None
    response.data = {"error": _error_body(exc, response.data)}
    return response


def _error_body(exc, data) -> dict:
    if isinstance(exc, exceptions.ValidationError):
        return {"code": "invalid", "message": "Invalid input.", "details": data}

    detail = getattr(exc, "detail", None)
    if isinstance(detail, exceptions.ErrorDetail):
        return {"code": detail.code or "error", "message": str(detail), "details": None}

    return {
        "code": getattr(exc, "default_code", "error"),
        "message": str(getattr(exc, "default_detail", "Request failed.")),
        "details": data,
    }
