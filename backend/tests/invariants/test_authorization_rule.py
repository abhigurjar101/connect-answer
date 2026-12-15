"""Invariant: one authorization rule, and staff are refused on client routes (D49, slice 1).

Rule (AIDocs/architecture/authorization-base.md "What changes" 1, 2 and 5; blueprint 09 §2-3):
a staff principal is refused by `require_permission` unless the route says `staff=True`, and
every functionality in the code catalog carries display metadata (`kind` 1..5, `description`).
The database half of the rule is in `test_authorization_rule_db.py`.
"""

from collections.abc import AsyncIterator
from uuid import UUID

import pytest
from authz_probe import probe_client

from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import set_databases
from connect.platform.security.catalog import (
    FEATURES,
    ORGANIZATION_SETUP,
    Functionality,
    Level,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
PERSON = UUID("22222222-2222-4222-8222-222222222222")


@pytest.fixture(autouse=True)
async def _no_stale_databases() -> AsyncIterator[None]:
    """A client reaching the check builds the process-wide databases from these dummy
    settings; forget them so a later database test builds its own."""
    yield
    await set_databases(None)


def _settings() -> Settings:
    return Settings(_env_file=None, env="local")  # type: ignore[call-arg]


def _call(*, kind: str, level: Level = Level.READ, **options: bool) -> int:
    client = probe_client(
        _settings(),
        user_id=PERSON,
        tenant_id=TENANT,
        kind=kind,  # type: ignore[arg-type]
        code=ORGANIZATION_SETUP,
        level=level,
        **options,
    )
    return client.get(f"/tenants/{TENANT}/probe").status_code


@pytest.mark.parametrize("level", [Level.READ, Level.WRITE])
def test_a_staff_principal_is_refused_on_a_client_route(level: Level) -> None:
    """Criterion 4: `needs(code, level)` without `staff=True` answers staff with 403."""
    assert _call(kind="staff", level=level) == 403


@pytest.mark.parametrize("level", [Level.READ, Level.WRITE])
def test_a_route_that_opts_in_lets_staff_through_without_a_tenant_grant_lookup(
    level: Level,
) -> None:
    """Criterion 4: `needs(code, level, staff=True)` lets staff in. No tenant database is
    configured here, so any grant lookup would fail the request instead of answering 200."""
    assert _call(kind="staff", level=level, staff=True) == 200


def test_staff_true_does_not_open_the_route_to_a_client_without_a_grant() -> None:
    """`staff=True` widens the route to staff only; a client still needs a grant, and a client
    with no organization database behind them is not let in."""
    assert _call(kind="client", staff=True) != 200


def test_every_catalog_functionality_has_a_kind_from_one_to_five() -> None:
    """Criterion 6: kind is 1 screen, 2 tab, 3 action, 4 form, 5 API."""
    for feature in FEATURES:
        for item in feature.functionalities:
            assert 1 <= item.kind <= 5, item.code  # type: ignore[attr-defined]


def test_a_functionality_defaults_to_a_screen_with_no_description() -> None:
    """Spec: `catalog.Functionality` gains `kind: int` (default 1) and `description: str`
    (default "")."""
    item = Functionality(code="x.y", name="X")
    assert item.kind == 1  # type: ignore[attr-defined]
    assert item.description == ""  # type: ignore[attr-defined]
