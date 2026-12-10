"""Branding, short links and the phone app's version rule, with no database. Every value
is invented."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from connect.modules.tenants.application.branding import OrganizationLook
from connect.modules.tenants.domain.branding import (
    Branding,
    ShortLink,
    check_target,
    contrast_ink,
    new_code,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.mobile.versions import AppVersionRule, check_rule, need, parse_version

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
ME = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 3, 15, tzinfo=UTC)


class MemoryLook:
    def __init__(self) -> None:
        self.saved: dict[UUID, Branding] = {}
        self.rows: dict[tuple[UUID, str], ShortLink] = {}

    async def branding(self, tenant_id: UUID) -> Branding | None:
        return self.saved.get(tenant_id)

    async def save_branding(
        self, tenant_id: UUID, branding: Branding, *, by: UUID, now: datetime
    ) -> None:
        self.saved[tenant_id] = branding

    async def links(self, tenant_id: UUID) -> list[ShortLink]:
        return [link for (t, _), link in self.rows.items() if t == tenant_id]

    async def link(self, tenant_id: UUID, code: str) -> ShortLink | None:
        return self.rows.get((tenant_id, code))

    async def add_link(self, link: ShortLink) -> None:
        self.rows[(link.tenant_id, link.code)] = link

    save_link = add_link


class MemoryRegistry:
    def __init__(self) -> None:
        self.codes: dict[str, UUID] = {}

    async def claim(self, code: str, tenant_id: UUID, now: datetime) -> bool:
        if code in self.codes:
            return False
        self.codes[code] = tenant_id
        return True

    async def owner(self, code: str) -> UUID | None:
        return self.codes.get(code)


def _look(codes: list[str] | None = None, clock: list[datetime] | None = None) -> OrganizationLook:
    queue = list(codes or [])
    at = clock or [NOW]
    return OrganizationLook(
        MemoryLook(),
        now=lambda: at[0],
        code=(lambda: queue.pop(0)) if codes else new_code,
    )


async def test_branding_is_checked_and_cleaned() -> None:
    look = _look()
    assert await look.branding(TENANT) == Branding()
    saved = await look.save_branding(
        TENANT,
        ME,
        Branding(
            display_name="  Sample   Supply ",
            accent_color="#0B6BCB",
            support_email="Help@Example.test",
        ),
    )
    assert saved.display_name == "Sample Supply" and saved.accent_color == "#0b6bcb"
    assert saved.support_email == "help@example.test"
    for bad in (
        Branding(accent_color="blue"),
        Branding(support_email="not-an-email"),
        Branding(support_phone="call me"),
        Branding(display_name="x" * 121),
    ):
        with pytest.raises(ValidationError):
            await look.save_branding(TENANT, ME, bad)
    assert contrast_ink("#ffffff") == "#000000" and contrast_ink("#0b3d91") == "#ffffff"


def test_a_short_link_opens_only_our_own_pages() -> None:
    assert check_target("/p/portal/abc") == "/p/portal/abc"
    assert check_target("/app/orders?status=open") == "/app/orders?status=open"
    for bad in (
        "https://evil.test",
        "//evil.test",
        "/p/../admin",
        "/admin",
        "javascript:x",
        "/p//x",
    ):
        with pytest.raises(ValidationError):
            check_target(bad)


async def test_short_links_claim_a_free_code_expire_and_switch_off() -> None:
    clock = [NOW]
    registry = MemoryRegistry()
    registry.codes["aaaaaaa"] = OTHER
    look = _look(["aaaaaaa", "bbbbbbb", "ccccccc"], clock)
    link = await look.add_link(TENANT, ME, registry, target="/p/portal/x", label="Portal", days=2)
    assert link.code == "bbbbbbb" and registry.codes["bbbbbbb"] == TENANT
    assert await look.follow(TENANT, "bbbbbbb") == "/p/portal/x"
    assert (await look.links(TENANT))[0].uses == 1
    await look.switch_link(TENANT, "bbbbbbb", on=False)
    assert await look.follow(TENANT, "bbbbbbb") is None
    await look.switch_link(TENANT, "bbbbbbb", on=True)
    clock[0] = NOW + timedelta(days=3)
    assert await look.follow(TENANT, "bbbbbbb") is None
    assert await look.follow(TENANT, "zzzzzzz") is None
    with pytest.raises(NotFoundError):
        await look.switch_link(TENANT, "zzzzzzz", on=False)
    with pytest.raises(ValidationError):
        await look.add_link(TENANT, ME, registry, target="/p/x", label="", days=0)


async def test_no_free_code_is_a_conflict() -> None:
    registry = MemoryRegistry()
    registry.codes["aaaaaaa"] = OTHER
    look = _look(["aaaaaaa"] * 5)
    with pytest.raises(ConflictError):
        await look.add_link(TENANT, ME, registry, target="/p/x", label="")


def test_the_phone_app_version_rule() -> None:
    rule = AppVersionRule("ios", minimum="1.2", latest="1.4.1")
    assert parse_version("1.2") == (1, 2, 0)
    assert need(None, "0.1.0") == "none"
    assert need(rule, "1.1.9") == "required"
    assert need(rule, "1.2.0") == "ready"
    assert need(rule, "1.4.1") == "none" and need(rule, "2.0") == "none"
    with pytest.raises(ValidationError):
        need(rule, "one")
    with pytest.raises(ValidationError):
        check_rule(AppVersionRule("ios", minimum="2.0", latest="1.0"))
    with pytest.raises(ValidationError):
        check_rule(AppVersionRule("android", minimum="1.0", latest="1.0", store_url="http://x"))
