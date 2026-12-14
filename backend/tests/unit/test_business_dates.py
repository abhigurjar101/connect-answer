"""Business dates are the tenant's calendar day, never the server's or UTC (platform base (c))."""

from datetime import UTC, date, datetime
from typing import cast

import pytest

from connect.platform.common.errors import ValidationError
from connect.platform.common.time import business_date, business_today

# 04:30 UTC on 1 January is still 23:30 on 31 December in New York.
NEW_YEAR_UTC = datetime(2027, 1, 1, 4, 30, tzinfo=UTC)


def test_the_date_is_the_tenants_day_not_utc() -> None:
    assert business_date(NEW_YEAR_UTC, "America/New_York") == date(2026, 12, 31)
    assert business_date(NEW_YEAR_UTC, "Asia/Kolkata") == date(2027, 1, 1)
    assert business_today("America/New_York", now=NEW_YEAR_UTC) == date(2026, 12, 31)


@pytest.mark.parametrize("zone", ["", "Mars/Olympus_Mons", "../etc/passwd", "America", None])
def test_no_zone_or_an_unknown_one_is_refused(zone: str | None) -> None:
    with pytest.raises(ValidationError):
        business_date(NEW_YEAR_UTC, cast(str, zone))  # a NULL zone from a bad row


def test_a_naive_time_is_refused() -> None:
    with pytest.raises(ValueError, match="aware"):
        business_date(datetime(2027, 1, 1, 4, 30), "America/New_York")
