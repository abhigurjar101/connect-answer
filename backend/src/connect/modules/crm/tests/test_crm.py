"""The CRM's own rules, with no database: the account and visit plan moves, the checks on
what a person types, the goal and settings limits, and the "gone quiet" rule. All values
are invented."""

from __future__ import annotations

from datetime import date
from uuid import UUID

import pytest

from connect.modules.crm.domain.accounts import (
    check_account_move,
    clean_email,
    clean_phone,
    tier_of,
)
from connect.modules.crm.domain.plans import (
    Settings,
    check_goal,
    check_plan_move,
    check_settings,
    check_stop,
    gone_quiet,
    quiet_windows,
)
from connect.platform.common.errors import ConflictError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")


def test_account_moves_follow_the_table() -> None:
    assert check_account_move("prospect", "active", "") == ""
    assert check_account_move("active", "dormant", "  quiet   lately ") == "quiet lately"
    with pytest.raises(ConflictError, match="cannot be made"):
        check_account_move("prospect", "dormant", "")
    with pytest.raises(ConflictError, match="already"):
        check_account_move("active", "active", "")
    with pytest.raises(ValidationError, match="say why"):
        check_account_move("active", "lost", "")
    with pytest.raises(ValidationError, match="say why"):
        check_account_move("lost", "prospect", " ")
    assert check_account_move("lost", "prospect", "New office manager") == "New office manager"


def test_plan_moves() -> None:
    assert check_plan_move("planned", "done", "") == ""
    with pytest.raises(ValidationError):
        check_plan_move("planned", "cancelled", "")
    with pytest.raises(ConflictError):
        check_plan_move("done", "planned", "reopen")


def test_what_a_person_types_is_checked() -> None:
    assert clean_email(" Pat@Example.TEST ") == "pat@example.test"
    with pytest.raises(ValidationError):
        clean_email("not an address")
    assert clean_phone("(555) 010-0000") == "(555) 010-0000"
    with pytest.raises(ValidationError):
        clean_phone("call me")
    with pytest.raises(ValidationError):
        tier_of("z")
    with pytest.raises(ValidationError):
        check_stop(2)
    assert check_stop(45) == 45


def test_goal_and_settings_limits() -> None:
    check_goal(date(2026, 11, 1), date(2026, 11, 30), 12)
    with pytest.raises(ValidationError, match="before"):
        check_goal(date(2026, 11, 30), date(2026, 11, 1), 12)
    with pytest.raises(ValidationError, match="target"):
        check_goal(date(2026, 11, 1), date(2026, 11, 30), 0)
    with pytest.raises(ValidationError, match="period"):
        check_goal(date(2026, 1, 1), date(2027, 6, 1), 5)
    with pytest.raises(ValidationError):
        check_settings(Settings(TENANT, quiet_days=3))
    assert check_settings(Settings(TENANT)).quiet_days == 60


def test_gone_quiet_needs_a_history_of_referrals() -> None:
    settings = Settings(TENANT, quiet_days=60, history_days=180, min_referrals=2)
    windows = quiet_windows(settings, date(2026, 11, 27))
    assert windows.recent_start == date(2026, 9, 28)
    assert windows.before_end == date(2026, 9, 27)
    assert windows.before_start == date(2026, 4, 1)
    assert gone_quiet(settings, recent=0, before=2)
    assert not gone_quiet(settings, recent=0, before=1)
    assert not gone_quiet(settings, recent=1, before=9)
