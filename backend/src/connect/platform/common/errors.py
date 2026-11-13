"""Application errors mapped to HTTP responses by the API host."""


class ConnectError(Exception):
    """Base error for failures the API can explain to a caller."""

    code = "error"
    status_code = 400

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ValidationError(ConnectError):
    code = "validation_error"
    status_code = 422


class UnauthorizedError(ConnectError):
    code = "unauthorized"
    status_code = 401


class PermissionDeniedError(ConnectError):
    code = "permission_denied"
    status_code = 403


class NotFoundError(ConnectError):
    code = "not_found"
    status_code = 404


class ConflictError(ConnectError):
    code = "conflict"
    status_code = 409


class ServiceUnavailableError(ConnectError):
    code = "service_unavailable"
    status_code = 503


class IntegrationNotConfigured(ConnectError):
    code = "integration_not_configured"
    status_code = 503


class RateLimitedError(ConnectError):
    code = "rate_limited"
    status_code = 429
