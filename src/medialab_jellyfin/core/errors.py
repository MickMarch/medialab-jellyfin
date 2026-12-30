"""Application error codes and base exception for structured error responses."""

from enum import Enum

from medialab_contracts import CommonErrorCode


class ErrorCode(str, Enum):
    """Service error codes: the shared CommonErrorCode set plus service-specific
    codes. Shared values are sourced from CommonErrorCode so a rename there
    surfaces in the superset test."""

    UNAUTHORIZED = CommonErrorCode.UNAUTHORIZED.value
    RATE_LIMITED = CommonErrorCode.RATE_LIMITED.value
    INVALID_INPUT = CommonErrorCode.INVALID_INPUT.value
    INTERNAL_ERROR = CommonErrorCode.INTERNAL_ERROR.value
    PATH_NOT_FOUND = CommonErrorCode.PATH_NOT_FOUND.value
    PERMISSION_DENIED = CommonErrorCode.PERMISSION_DENIED.value
    JELLYFIN_UNAVAILABLE = "JELLYFIN_UNAVAILABLE"
    LIBRARY_NOT_FOUND = "LIBRARY_NOT_FOUND"
    LIBRARY_AMBIGUOUS = "LIBRARY_AMBIGUOUS"
    TITLE_NOT_FOUND = "TITLE_NOT_FOUND"
    ACCOUNT_NOT_FOUND = "ACCOUNT_NOT_FOUND"
    SIGN_IN_REFUSED = "SIGN_IN_REFUSED"
    NOT_A_PICTURE = "NOT_A_PICTURE"


class AppException(Exception):
    def __init__(self, status_code: int, code: ErrorCode, detail: str) -> None:
        self.status_code = status_code
        self.code = code
        self.detail = detail
