"""The text of account emails. Plain text, one link at most.

The link carries the token after `#`, so it is never sent to a web server or written to
an access log. The page reads it in the browser and posts it to the API.
"""

from dataclasses import dataclass

SUPPORT_EMAIL = "sales@connectanswer.com"


@dataclass(frozen=True, slots=True)
class Email:
    subject: str
    body: str


def _greeting(full_name: str) -> str:
    first = full_name.split()[0] if full_name.split() else ""
    return f"Hello {first}," if first else "Hello,"


def _link(web_base_url: str, path: str, token: str, organization: str = "") -> str:
    # The organization code rides along, so the page knows whose database to ask (D33).
    extra = f"&org={organization}" if organization else ""
    return f"{web_base_url.rstrip('/')}{path}#token={token}{extra}"


def verification_email(*, full_name: str, web_base_url: str, token: str) -> Email:
    return Email(
        subject="Verify your email for Connect Answer",
        body=(
            f"{_greeting(full_name)}\n\n"
            "Thanks for registering your organization with Connect Answer. "
            "Open this link to verify your email address:\n\n"
            f"{_link(web_base_url, '/verify-email', token)}\n\n"
            "The link works once and expires in 24 hours. "
            "If you did not register, you can ignore this email.\n\n"
            f"Questions: {SUPPORT_EMAIL}\n"
        ),
    )


def password_reset_email(
    *, full_name: str, web_base_url: str, token: str, organization: str = ""
) -> Email:
    return Email(
        subject="Reset your Connect Answer password",
        body=(
            f"{_greeting(full_name)}\n\n"
            "Open this link to choose a new password:\n\n"
            f"{_link(web_base_url, '/reset-password', token, organization)}\n\n"
            "The link works once and expires in 1 hour. "
            "If you did not ask for it, you can ignore this email and your password stays "
            "the same.\n\n"
            f"Questions: {SUPPORT_EMAIL}\n"
        ),
    )


def duplicate_registration_email(*, full_name: str, web_base_url: str) -> Email:
    base = web_base_url.rstrip("/")
    return Email(
        subject="You already have a Connect Answer account",
        body=(
            f"{_greeting(full_name)}\n\n"
            "Someone tried to register a new organization with this email address. "
            "You already have an account, so nothing was created.\n\n"
            f"Sign in: {base}/login\n"
            f"Forgot your password: {base}/forgot-password\n\n"
            "If this was not you, you do not need to do anything.\n\n"
            f"Questions: {SUPPORT_EMAIL}\n"
        ),
    )


def password_changed_email(*, full_name: str) -> Email:
    return Email(
        subject="Your Connect Answer password was changed",
        body=(
            f"{_greeting(full_name)}\n\n"
            "The password for your Connect Answer account was just changed, and every "
            "device was signed out.\n\n"
            f"If this was not you, contact us right away: {SUPPORT_EMAIL}\n"
        ),
    )
