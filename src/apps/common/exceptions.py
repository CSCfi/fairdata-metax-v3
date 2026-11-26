from rest_framework import status
from rest_framework.exceptions import APIException, AuthenticationFailed
from rest_framework.views import exception_handler as default_handler

from apps.common.helpers import get_attr_or_item


class TopLevelValidationError(APIException):
    """Validation error that is raised to top level instead of serializer trying to gather all errors.

    Useful when same error output is desired outside serialization and e.g. in a nested serializer.
    """

    status_code = status.HTTP_400_BAD_REQUEST


class ResourceLocked(APIException):
    """Modifications to resource are prevented due to it being locked for some purpose."""

    default_detail = "Resource is locked."
    status_code = status.HTTP_423_LOCKED
    default_code = "locked"


def exception_handler(exc, context):
    """Handler for DRF exceptions."""

    # Include error codes for authentication errors to
    # make it easier for other services to determine
    # cause of failure.
    response = default_handler(exc, context)

    # Now add the HTTP status code to the response.
    if response is not None and isinstance(exc, AuthenticationFailed):
        response.data["code"] = get_attr_or_item(exc.detail, "code")

    return response


class ServiceUnavailableError(APIException):
    status_code = 503
    default_detail = "Service temporarily unavailable, try again later."
    default_code = "service_unavailable"
