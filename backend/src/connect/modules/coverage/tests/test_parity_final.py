"""The final parity rows of coverage, with storage in memory: the benefit order on
coverage's own routes, member id and Medicare MBI formats, the insurance expiry list, payer
access by branch with an eligibility identity and ids per route, and authorization usage
across orders and periods, one authorization on several orders, carry forward, a renewal
superseding the approval it renews, the communication log and the setup day. All names and
numbers are invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest

from connect.modules.coverage.application.authorizations import AuthorizationService
from connect.modules.coverage.application.payers import PayerService
from connect.modules.coverage.application.policies import PolicyService
from connect.modules.coverage.domain.authorizations import (
    AuthLine,
    Authorization,
    AuthUse,
    Communication,
    Decision,
    clean_lines,
    period_start,
    setup_problem,
    usage,
)
from connect.modules.coverage.domain.checks import LinePick, current_picks
from connect.modules.coverage.domain.document import document_of
from connect.modules.coverage.domain.lists import DEFAULT_LISTS
from connect.modules.coverage.domain.numbers import fits, mbi_problem, member_id_problems
from connect.modules.coverage.domain.payers import EligibilityIdentity, Payer, clean_payer
from connect.modules.coverage.domain.policies import Policy, check_benefit_order
from connect.modules.coverage.domain.verdict import OrderLine, Verdict, VerdictInput, read_verdict
from connect.modules.coverage.tests.check_fakes import neutral_document
from connect.modules.coverage.tests.fakes import (
    FixedLists,
    KnownPeople,
    MemoryAuthorizationStore,
    MemoryPayerStore,
    MemoryPolicyStore,
)
from connect.modules.coverage.tests.test_verdict import SENT, three_lines
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
ORDER = UUID("77777777-7777-4777-8777-777777777771")
LATER = UUID("77777777-7777-4777-8777-777777777772")
THIRD = UUID("77777777-7777-4777-8777-777777777773")
BRANCH = UUID("99999999-9999-4999-8999-999999999991")
ELSEWHERE = UUID("99999999-9999-4999-8999-999999999992")
NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)


# ---- member ids ---------------------------------------------------------------------------


def test_an_mbi_follows_the_published_format() -> None:
    assert mbi_problem("1EG4-TE5-MK73") == ""
    assert mbi_problem("1eg4te5mk73") == ""
    assert "old Medicare number" in mbi_problem("123456789A")
    assert "11 letters and digits" in mbi_problem("1EG4TE5MK7")
    # S, L, O, I, B and Z are never used; position 1 is never 0.
    assert "not a Medicare number" in mbi_problem("1SG4TE5MK73")
    assert "not a Medicare number" in mbi_problem("0EG4TE5MK73")


def test_a_member_id_fits_its_payer() -> None:
    assert fits("XQB123456789", "XQB#########")
    assert not fits("XQA123456789", "XQB#########")
    assert fits("W1234567", "@#*")
    assert not fits("12", "@#*")
    blue = clean_payer(Payer("BLU01", "Sample Blue", member_id_formats=("xqb#########",)))
    assert blue.member_id_formats == ("XQB#########",)
    assert member_id_problems("XQB123456789", blue) == ()
    assert "looks like XQB#########" in member_id_problems("123", blue)[0]
    medicare = Payer("MCR01", "Sample Medicare", medicare=True)
    assert member_id_problems("1EG4-TE5-MK73", medicare) == ()
    assert member_id_problems("123456789A", medicare)
    assert member_id_problems("AB$12", None) == (
        "a member id has only letters, digits, dashes and spaces",
    )
    with pytest.raises(ValidationError, match="only at the end"):
        clean_payer(Payer("BLU01", "Sample Blue", member_id_formats=("XQB*#",)))


# ---- policies -----------------------------------------------------------------------------


def _policy(level: str = "P", **changes: object) -> Policy:
    base = Policy(
        id=UUID(int=0),
        tenant_id=TENANT,
        contact_id=PERSON,
        level=level,
        created_at=NOW,
        updated_at=NOW,
        payer_id="SHP01",
        member_id="ZZT0001234",
        starts="2026-01-01",
    )
    return replace(base, **changes)  # pyright: ignore[reportArgumentType]


def _policies() -> tuple[PolicyService, MemoryPolicyStore, MemoryPayerStore]:
    store = MemoryPolicyStore()
    payers = MemoryPayerStore()
    payers.lists[TENANT] = [
        Payer("SHP01", "Sample Health Plan"),
        Payer("MCR01", "Sample Medicare", medicare=True),
    ]
    count = iter(range(1, 10000))
    service = PolicyService(
        store,
        FixedLists(DEFAULT_LISTS),
        KnownPeople(PERSON),
        now=lambda: NOW,
        new_id=lambda: UUID(int=next(count)),
        payers=payers,
    )
    return service, store, payers


async def test_a_secondary_needs_a_primary_on_coverage_routes() -> None:
    service, _store, _payers = _policies()
    with pytest.raises(ValidationError, match=r"secondary policy .* needs a primary"):
        await service.add(TENANT, USER, _policy("S"))
    with pytest.raises(ValidationError, match=r"tertiary policy .* needs a primary or secondary"):
        await service.add(TENANT, USER, _policy("T"))
    primary = await service.add(TENANT, USER, _policy("P"))
    await service.add(TENANT, USER, _policy("S", member_id="ZZS1"))
    await service.add(TENANT, USER, _policy("T", member_id="ZZT1"))
    # The primary cannot go while the secondary and tertiary lean on it alone...
    with pytest.raises(ValidationError, match="needs a primary"):
        await service.set_active(TENANT, USER, primary.id, False)
    await service.end(TENANT, USER, primary.id, "2026-12-31")
    # Worker's comp stands alone.
    await service.add(TENANT, USER, _policy("W", member_id="WC1"))


def test_the_benefit_order_reads_dates() -> None:
    primary = _policy("P", id=UUID(int=1), ends="2026-06-30")
    later = _policy("S", id=UUID(int=2), starts="2026-07-01")
    with pytest.raises(ValidationError):
        check_benefit_order([primary, later])
    check_benefit_order([primary, replace(later, starts="2026-06-30")])
    check_benefit_order([primary, replace(later, active=False)])


async def test_the_member_id_is_checked_against_its_payer_when_saved() -> None:
    service, _store, _payers = _policies()
    assert await service.number_problems(TENANT, "MCR01", "1EG4-TE5-MK73") == ()
    with pytest.raises(ValidationError, match="old Medicare number"):
        await service.add(TENANT, USER, _policy("P", payer_id="MCR01", member_id="123456789A"))
    kept = await service.add(TENANT, USER, _policy("P", payer_id="MCR01", member_id="1EG4TE5MK73"))
    # A loaded record is kept as the existing product had it.
    await service.add(
        TENANT,
        USER,
        _policy("S", payer_id="MCR01", member_id="123456789A", starts="2025-01-01"),
        legacy_id="L-1",
    )
    assert kept.member_id == "1EG4TE5MK73"


async def test_the_insurance_expiry_list() -> None:
    service, _store, _payers = _policies()
    soon = await service.add(TENANT, USER, _policy("P", ends="2026-12-20"))
    await service.add(TENANT, USER, _policy("W", member_id="WC1", ends="2027-06-01"))
    ended = await service.add(TENANT, USER, _policy("T", member_id="ZZT2", ends="2026-11-20"))
    found, total = await service.ending(TENANT, days=30)
    assert [p.id for p in found] == [soon.id] and total == 1
    found, _total = await service.ending(TENANT, days=30, include_ended=True)
    assert [p.id for p in found] == [ended.id, soon.id]
    with pytest.raises(ValidationError, match="between 1 and 365"):
        await service.ending(TENANT, days=0)


# ---- payers --------------------------------------------------------------------------------


async def test_payer_access_by_branch_identity_and_ids_per_route() -> None:
    payer = clean_payer(
        Payer(
            "SHP01",
            "Sample Health Plan",
            branch_ids=(BRANCH, BRANCH),
            route_ids=(("claims", " SHPCLM "), ("remittance", "")),
            eligibility_identity=EligibilityIdentity(npi="123-456-7893", tax_id="12-3456789"),
            eligibility_payer_id="SHPELG",
        )
    )
    assert payer.branch_ids == (BRANCH,)
    assert payer.id_for("claims") == "SHPCLM"
    assert payer.id_for("remittance") == "SHP01"
    assert payer.id_for("eligibility") == "SHPELG"
    assert payer.eligibility_identity == EligibilityIdentity("1234567893", "", "123456789")
    assert payer.offered_at(BRANCH) and not payer.offered_at(ELSEWHERE)
    assert payer.offered_at(None)
    assert Payer("X", "Any branch").offered_at(ELSEWHERE)
    with pytest.raises(ValidationError, match="10 digits"):
        clean_payer(Payer("X", "Y", eligibility_identity=EligibilityIdentity(npi="12")))
    with pytest.raises(ValidationError, match="unknown route"):
        clean_payer(Payer("X", "Y", route_ids=(("fax", "1"),)))

    store = MemoryPayerStore()
    service = PayerService(store)
    await service.add(TENANT, payer)
    await service.add(TENANT, Payer("OTH01", "Other Plan"))
    found, _total = await service.payers(TENANT, branch_id=ELSEWHERE)
    assert [p.payer_id for p in found] == ["OTH01"]
    # A whole list saved without the new fields keeps them.
    await service.replace_all(
        TENANT, [Payer("SHP01", "Sample Health Plan"), Payer("OTH01", "Other Plan")]
    )
    kept = await service.existing(TENANT, "SHP01")
    assert kept.branch_ids == (BRANCH,) and kept.id_for("claims") == "SHPCLM"


# ---- authorizations ------------------------------------------------------------------------


def _authorizations() -> tuple[AuthorizationService, MemoryAuthorizationStore]:
    store = MemoryAuthorizationStore()
    payers = MemoryPayerStore()
    payers.lists[TENANT] = [Payer("SHP01", "Sample Health Plan")]
    count = iter(range(1, 10000))
    service = AuthorizationService(
        store, payers, now=lambda: NOW, new_id=lambda: UUID(int=next(count))
    )
    return service, store


def _new(**changes: object) -> Authorization:
    base = Authorization(
        id=UUID(int=0),
        tenant_id=TENANT,
        case_id=None,
        order_id=ORDER,
        kind="first",
        payer_id="SHP01",
        payer_name="",
        channel="portal",
        status="drafted",
        created_at=NOW,
        updated_at=NOW,
    )
    return replace(base, **changes)  # pyright: ignore[reportArgumentType]


def _line(hcpcs: str, approved: int | None, period: str = "", per: int | None = None) -> AuthLine:
    return AuthLine(
        UUID(int=0),
        TENANT,
        UUID(int=0),
        hcpcs,
        approved,
        period=period,  # pyright: ignore[reportArgumentType]
        units_per_period=per,
    )


async def _approved(service: AuthorizationService, *lines: AuthLine) -> UUID:
    view = await service.add(TENANT, USER, _new(), lines)
    auth_id = view.authorization.id
    await service.decide(
        TENANT,
        USER,
        auth_id,
        Decision("approved", number="A-1", starts="2026-11-01", ends="2027-10-31"),
    )
    return auth_id


def test_lines_with_a_period_need_their_units() -> None:
    with pytest.raises(ValidationError, match="units allowed each month"):
        clean_lines([_line("A7030", 12, "month")])
    with pytest.raises(ValidationError, match="need a period"):
        clean_lines([_line("A7030", 12, "", 1)])
    assert period_start(date(2026, 8, 17), "quarter") == date(2026, 7, 1)
    assert period_start(date(2026, 8, 17), "year") == date(2026, 1, 1)


async def test_usage_across_orders_and_periods() -> None:
    service, store = _authorizations()
    auth_id = await _approved(service, _line("A7030", 12, "month", 1), _line("E0601", 1))
    with pytest.raises(ConflictError, match="link it first"):
        await service.use_units(TENANT, USER, auth_id, "A7030", 1, order_id=LATER)
    await service.link_order(TENANT, USER, auth_id, LATER)
    await service.use_units(
        TENANT, USER, auth_id, "A7030", 1, order_id=ORDER, service_date="2026-11-05"
    )
    # A second unit in the same month is over the month's allowance...
    with pytest.raises(ConflictError, match="remain for this month"):
        await service.use_units(
            TENANT, USER, auth_id, "A7030", 1, order_id=LATER, service_date="2026-11-20"
        )
    # ...the next month is fine, on the linked order.
    view = await service.use_units(
        TENANT, USER, auth_id, "A7030", 1, order_id=LATER, service_date="2026-12-02"
    )
    # Outside the authorization's dates is refused.
    with pytest.raises(ConflictError, match="outside the authorization's dates"):
        await service.use_units(TENANT, USER, auth_id, "E0601", 1, service_date="2027-11-01")
    line = next(item for item in view.lines if item.hcpcs == "A7030")
    assert line.units_used == 2 and line.units_remaining == 10
    summary = next(item for item in view.usage if item.hcpcs == "A7030")
    assert dict(summary.by_order) == {ORDER: 1, LATER: 1}
    assert summary.by_period == (("2026-12-01", 1, 0), ("2026-11-01", 1, 0))
    assert len(store.use_rows) == 2
    # An order units were used for stays linked.
    with pytest.raises(ConflictError, match="give them back"):
        await service.unlink_order(TENANT, USER, auth_id, LATER)
    await service.use_units(
        TENANT, USER, auth_id, "A7030", -1, order_id=LATER, service_date="2026-12-02"
    )
    view = await service.unlink_order(TENANT, USER, auth_id, LATER)
    assert view.orders == ()
    with pytest.raises(ConflictError, match="own order"):
        await service.unlink_order(TENANT, USER, auth_id, ORDER)


def test_usage_summary_without_a_period() -> None:
    line = replace(_line("E0601", 1), id=UUID(int=9))
    use = AuthUse(UUID(int=1), TENANT, UUID(int=0), line.id, "E0601", 1, NOW, order_id=ORDER)
    assert usage([line], [use])[0].by_order == ((ORDER, 1),)
    assert usage([line], [use])[0].by_period == ()


async def test_one_authorization_on_several_orders_and_carry_forward() -> None:
    service, _store = _authorizations()
    auth_id = await _approved(service, _line("E0601", 1))
    await service.link_order(TENANT, USER, auth_id, LATER)
    with pytest.raises(ConflictError, match="already on this authorization"):
        await service.link_order(TENANT, USER, auth_id, LATER)
    view = await service.link_order(TENANT, USER, auth_id, THIRD, how="carried")
    assert [(k.order_id, k.how) for k in view.orders] == [(LATER, "linked"), (THIRD, "carried")]
    # An order's list includes the authorizations linked to it.
    found, _total = await service.page(TENANT, order_id=THIRD)
    assert [a.id for a in found] == [auth_id]
    assert any("Carried forward" in line.result for line in view.log)
    draft = await service.add(TENANT, USER, _new(order_id=UUID(int=77)))
    with pytest.raises(ConflictError, match="only an approved"):
        await service.link_order(TENANT, USER, draft.authorization.id, LATER, how="carried")


async def test_a_renewal_approval_cancels_the_approval_it_supersedes() -> None:
    service, store = _authorizations()
    auth_id = await _approved(service, _line("E0601", 1))
    renewal = await service.renew(TENANT, USER, auth_id)
    await service.decide(
        TENANT,
        USER,
        renewal.authorization.id,
        Decision("approved", number="A-2", starts="2027-11-01", ends="2028-10-31"),
    )
    earlier = store.rows[auth_id]
    assert earlier.status == "cancelled" and earlier.superseded_by == renewal.authorization.id
    view = await service.view(TENANT, auth_id)
    assert any(w.kind == "superseded" for w in view.warnings)
    assert any("Superseded by renewal A-2" in line.result for line in view.log)


async def test_the_communication_log() -> None:
    service, _store = _authorizations()
    view = await service.add(TENANT, USER, _new())
    auth_id = view.authorization.id
    view = await service.communicate(
        TENANT,
        USER,
        auth_id,
        Communication(
            "email", "sent", NOW - timedelta(hours=1), " Clinical notes  sent ", contact="Pat"
        ),
    )
    line = next(item for item in view.log if item.channel == "email")
    assert (line.channel, line.action, line.result, line.by) == (
        "email",
        "sent",
        "Clinical notes sent",
        USER,
    )
    with pytest.raises(ValidationError, match="in the future"):
        await service.communicate(
            TENANT, USER, auth_id, Communication("fax", "sent", NOW + timedelta(days=1), "Packet")
        )
    with pytest.raises(ValidationError, match="choose sent"):
        await service.communicate(
            TENANT, USER, auth_id, Communication("fax", "submitted", NOW, "Packet")
        )
    with pytest.raises(NotFoundError):
        await service.communicate(
            TENANT, USER, UUID(int=999), Communication("fax", "note", NOW, "x")
        )


async def test_the_setup_day_inside_the_authorization() -> None:
    service, _store = _authorizations()
    auth_id = await _approved(service, _line("E0601", 1))
    ok = await service.setup_check(TENANT, ORDER, date(2026, 11, 15))
    assert ok.ok and ok.problems == ()
    early = await service.setup_check(TENANT, ORDER, date(2026, 10, 15))
    assert not early.ok
    assert "must start on or before the setup day" in early.problems[0][1]
    none = await service.setup_check(TENANT, LATER, date(2026, 11, 15))
    assert not none.ok and none.problems == ()
    auth = await service.existing(TENANT, auth_id)
    assert setup_problem(auth, date(2027, 12, 1)).startswith("Authorization A-1 ended")


# ---- network benefits: the payer's line picked by hand ------------------------------------


def _read_cpap(picks: dict[str, str]) -> Verdict:
    two = tuple(e for e in three_lines() if "ALL OTHER DME" not in str(e.get("notes")))
    document = document_of(neutral_document(service_types=("DM",), entries=two))
    assert document is not None
    return read_verdict(
        VerdictInput(
            document=document,
            service_date=date(2026, 11, 27),
            service_types=("DM",),
            sent=SENT,
            asked_payer_id="SYN01",
            asked_payer_name="Synthetic Health Plan",
            lines=(OrderLine("cpap", "E0601", "rental", allowed_cents=10000),),
            picks=picks,
        )
    )


def test_a_line_picked_by_hand_is_used_and_said() -> None:
    unclear = _read_cpap({}).lines[0]
    assert unclear.choice == "unknown"
    where = unclear.candidates[1].where
    picks = current_picks(
        (
            LinePick("cpap", unclear.candidates[0].where, USER, NOW - timedelta(minutes=5)),
            LinePick("cpap", where, USER, NOW),
        )
    )
    assert picks == {"cpap": where}
    picked = _read_cpap(picks).lines[0]
    assert picked.choice == "yes" and "picked" in picked.choice_words
    assert len(picked.candidates) == 2
