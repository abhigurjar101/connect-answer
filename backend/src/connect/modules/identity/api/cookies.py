"""Set and clear the session cookie.

HttpOnly keeps page scripts from reading it. SameSite=Lax keeps other sites from sending
it on a form post. Secure is on everywhere except local development over plain HTTP.
"""

from fastapi import Response

from connect.platform.auth.sessions import session_cookie_name
from connect.platform.config.settings import Settings


def set_session_cookie(response: Response, token: str, settings: Settings) -> None:
    secure = settings.session_cookie_secure
    response.set_cookie(
        key=session_cookie_name(secure=secure),
        value=token,
        max_age=settings.session_lifetime_hours * 3600,
        path="/",
        secure=secure,
        httponly=True,
        samesite="lax",
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    secure = settings.session_cookie_secure
    response.delete_cookie(
        key=session_cookie_name(secure=secure),
        path="/",
        secure=secure,
        httponly=True,
        samesite="lax",
    )
