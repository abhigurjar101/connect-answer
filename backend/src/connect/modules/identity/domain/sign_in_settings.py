"""An organization's own sign-in settings.

- **Two-step sign-in for everyone.** When on, a person who signs in with a password must
  also give a code from an authenticator app; one who has none sets it up during that
  sign-in. A passkey already proves two things (the device and the person's fingerprint,
  face or PIN), so it is enough on its own.
- **Session length.** How long a sign-in lasts before the person signs in again, at most the
  platform's own limit. Empty follows the platform.
- **Lockout.** How many wrong passwords in a row lock an account for the platform's window.
  Empty follows the platform. An administrator can lift a lock early.

- **Password expiry.** Off unless the organization switches it on (final parity, 3 December
  2026: an owner decision, assumed OFF by default because current guidance, NIST SP 800-63B,
  advises against forcing periodic changes). When on, a password older than the chosen
  days no longer signs in; the person chooses a new one with "Forgot password". A passkey
  is not affected.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from connect.platform.common.errors import ValidationError

SESSION_HOURS: tuple[int, ...] = (1, 2, 4, 8, 12, 24)
LOCKOUT_MIN = 3
LOCKOUT_MAX = 10
PASSWORD_DAYS: tuple[int, ...] = (30, 60, 90, 180, 365)


@dataclass(frozen=True, slots=True)
class SignInSettings:
    require_two_step: bool = False
    # None follows the platform.
    session_hours: int | None = None
    lockout_failures: int | None = None
    # None: passwords never expire (the default).
    password_max_days: int | None = None
    updated_at: datetime | None = None
    updated_by: UUID | None = None


def check_settings(
    *,
    require_two_step: bool,
    session_hours: int | None,
    lockout_failures: int | None,
    password_max_days: int | None = None,
) -> SignInSettings:
    if session_hours is not None and session_hours not in SESSION_HOURS:
        allowed = ", ".join(str(item) for item in SESSION_HOURS)
        raise ValidationError(f"a session lasts one of {allowed} hours")
    if lockout_failures is not None and not LOCKOUT_MIN <= lockout_failures <= LOCKOUT_MAX:
        raise ValidationError(
            f"an account locks after {LOCKOUT_MIN} to {LOCKOUT_MAX} wrong passwords"
        )
    if password_max_days is not None and password_max_days not in PASSWORD_DAYS:
        allowed = ", ".join(str(item) for item in PASSWORD_DAYS)
        raise ValidationError(f"a password expires after one of {allowed} days, or never")
    return SignInSettings(
        require_two_step=require_two_step,
        session_hours=session_hours,
        lockout_failures=lockout_failures,
        password_max_days=password_max_days,
    )


def session_hours_for(settings: SignInSettings | None, platform_hours: int) -> int:
    """The organization's session length, never longer than the platform's."""
    if settings is None or settings.session_hours is None:
        return platform_hours
    return min(settings.session_hours, platform_hours)


def lockout_for(settings: SignInSettings | None, platform_failures: int) -> int:
    if settings is None or settings.lockout_failures is None:
        return platform_failures
    return settings.lockout_failures
