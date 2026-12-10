"""When Sam may send by itself."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from connect.modules.outreach.domain.agent import DEFAULT_SEND_DAYS, Settings

# The days an organization sends on unless it chooses others: Monday to Friday. Weekday
# numbers follow `datetime.weekday()`: Monday is 0. Each organization's own choice is
# `Settings.send_days`.
SEND_DAYS = frozenset(DEFAULT_SEND_DAYS)
# Most emails one pass sends. A pass runs every few minutes, so mail goes out gradually.
PER_PASS = 10


def in_window(now: datetime, settings: Settings) -> bool:
    """True on one of the organization's sending days, inside the sending hours, in its
    time zone."""
    local = now.astimezone(ZoneInfo(settings.time_zone))
    if local.weekday() not in settings.send_days:
        return False
    clock = local.strftime("%H:%M")
    return settings.window_start <= clock < settings.window_end


def in_hours(now: datetime, settings: Settings) -> bool:
    """True inside the sending hours, in the organization's time zone, on any day. Each
    campaign keeps its own sending days (`domain/pacing.py`)."""
    local = now.astimezone(ZoneInfo(settings.time_zone))
    clock = local.strftime("%H:%M")
    return settings.window_start <= clock < settings.window_end
