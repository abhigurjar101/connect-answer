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


class TenantStateError(ConnectError):
    """A tenant that cannot serve this request because of its state or its database.

    Raised after the tenant is resolved and before authentication (blueprint 16 §2). Each
    has its own code; `retry_after` becomes the Retry-After header.
    """

    retry_after: int | None = None

    def __init__(
        self, message: str, *, code: str, status_code: int, retry_after: int | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.retry_after = retry_after


def tenant_not_found() -> TenantStateError:
    # One code path and body for retired, purged and unknown tenants, so nobody can tell
    # them apart.
    return TenantStateError("tenant not found", code="tenant_not_found", status_code=404)


def tenant_provisioning() -> TenantStateError:
    return TenantStateError(
        "this workspace is being set up",
        code="tenant_provisioning",
        status_code=503,
        retry_after=30,
    )


def tenant_unavailable() -> TenantStateError:
    return TenantStateError(
        "this workspace is unavailable", code="tenant_unavailable", status_code=503, retry_after=300
    )


def tenant_suspended() -> TenantStateError:
    return TenantStateError("this workspace is suspended", code="tenant_suspended", status_code=403)


def tenant_database_unavailable() -> TenantStateError:
    return TenantStateError(
        "this workspace's data is unavailable for a moment",
        code="tenant_database_unavailable",
        status_code=503,
        retry_after=30,
    )


def control_plane_unavailable() -> TenantStateError:
    return TenantStateError(
        "the service is unavailable for a moment",
        code="control_plane_unavailable",
        status_code=503,
        retry_after=30,
    )
