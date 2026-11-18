"""When Sam may send by itself."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from connect.modules.outreach.domain.agent import Settings

# Monday to Friday. Weekday numbers follow `datetime.weekday()`: Monday is 0.
SEND_DAYS = frozenset({0, 1, 2, 3, 4})
# Most emails one pass sends. A pass runs every few minutes, so mail goes out gradually.
PER_PASS = 10


def in_window(now: datetime, settings: Settings) -> bool:
    """True on a weekday, inside the sending hours, in the organization's time zone."""
    local = now.astimezone(ZoneInfo(settings.time_zone))
    if local.weekday() not in SEND_DAYS:
        return False
    clock = local.strftime("%H:%M")
    return settings.window_start <= clock < settings.window_end
