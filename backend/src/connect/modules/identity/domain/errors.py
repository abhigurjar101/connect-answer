"""Sign-in failures the web app tells apart by code."""

from connect.platform.common.errors import ConnectError


class InvalidCredentialsError(ConnectError):
    """Wrong password, unknown email, or a disabled account. The caller is not told which."""

    code = "invalid_credentials"
    status_code = 401


class EmailNotVerifiedError(ConnectError):
    code = "email_not_verified"
    status_code = 403


class InvalidTokenError(ConnectError):
    """The emailed link is wrong, used, or expired. The caller is not told which."""

    code = "invalid_token"
    status_code = 400
