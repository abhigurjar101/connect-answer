# ruff: noqa: F811, F401
# pyright: reportPrivateUsage=false, reportUnusedImport=false
"""Opens, clicks and Results against PostgreSQL and real HTTP: only links we signed count,
a click cannot be turned into a redirect to anywhere, visits from scanners are told apart,
and one organization's database never holds another's numbers."""

from datetime import timedelta
from urllib.parse import quote
from uuid import UUID

from sqlalchemy import text
from test_outreach_public_http import OTHER, TENANT, Rig, rig

from connect.modules.outreach.application.tracking import click_url, open_url
from connect.modules.outreach.domain.sending import Send
from connect.modules.outreach.infrastructure.repository import (
    SqlReportStore,
    SqlSendStore,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

import pytest  # isort: skip

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

API = "https://api.example.test"
TARGET = "https://www.example.com/pricing?x=1"
PERSON = {"user-agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/120"}
SCANNER = {"user-agent": "Mozilla/5.0 (compatible; ProofpointURLDefense)"}


async def _send(rig: Rig, lead_id: UUID, *, test: bool = False) -> UUID:
    """A finished email, an hour ago, as the real clock sees it."""
    rig.use()
    when = utcnow() - timedelta(hours=1)
    send = Send(
        id=new_id(),
        tenant_id=TENANT,
        lead_id=lead_id,
        touch=1,
        to_address="pat@example.com",
        subject="Hi",
        status="sent",
        is_test=test,
        provider_message_id="m1",
        error="",
        created_at=when,
        finished_at=when,
    )
    store = SqlSendStore(rig.session)
    assert await store.begin(send)
    await store.finish(send.id, status="sent", message_id="m1", error="", now=when)
    await rig.session.commit()
    return send.id


async def _events(rig: Rig) -> list[tuple[str, bool]]:
    rig.use()
    rows = (
        await rig.session.execute(
            text("SELECT kind, likely_scanner FROM sales_events ORDER BY created_at")
        )
    ).all()
    await rig.session.rollback()
    return [(str(kind), bool(scanner)) for kind, scanner in rows]


async def test_an_open_is_recorded_and_a_forged_link_still_gets_the_image(rig: Rig) -> None:
    lead = await rig.hire("Example Co")
    send = await _send(rig, lead)
    good = open_url(rig.secrets, API, tenant_id=TENANT, send_id=send).replace(API, "")

    reply = rig.client.get(good, headers=PERSON)
    assert reply.status_code == 200
    assert reply.headers["content-type"] == "image/gif"
    assert reply.content.startswith(b"GIF89a")
    assert "no-store" in reply.headers["cache-control"]
    assert await _events(rig) == [("open", False)]

    forged = good[:-4] + "0000"
    again = rig.client.get(forged, headers=PERSON)
    assert again.status_code == 200
    assert again.content.startswith(b"GIF89a")
    assert await _events(rig) == [("open", False)]


async def test_a_visit_from_a_mail_scanner_is_marked_and_left_out_of_the_numbers(rig: Rig) -> None:
    lead = await rig.hire("Example Co")
    send = await _send(rig, lead)
    link = open_url(rig.secrets, API, tenant_id=TENANT, send_id=send).replace(API, "")
    rig.client.get(link, headers=SCANNER)
    rig.client.get(link, headers=PERSON)
    assert await _events(rig) == [("open", True), ("open", False)]

    rig.use()
    store = SqlReportStore(rig.session)
    [row] = await store.contacts(
        TENANT,
        query="",
        since=None,
        until=None,
        include_test=False,
        include_scanners=False,
        limit=10,
        offset=0,
    )
    assert (row.opens, row.emails_sent) == (1, 1)
    [with_scanners] = await store.contacts(
        TENANT,
        query="",
        since=None,
        until=None,
        include_test=False,
        include_scanners=True,
        limit=10,
        offset=0,
    )
    assert with_scanners.opens == 2
    await rig.session.rollback()


async def test_a_click_is_recorded_then_goes_only_to_the_address_that_was_signed(rig: Rig) -> None:
    lead = await rig.hire("Example Co")
    send = await _send(rig, lead)
    link = click_url(rig.secrets, API, tenant_id=TENANT, send_id=send, target=TARGET).replace(
        API, ""
    )

    moved = rig.client.get(link, headers=PERSON, follow_redirects=False)
    assert moved.status_code == 302
    assert moved.headers["location"] == TARGET
    assert await _events(rig) == [("click", False)]

    # The same token with another address is refused, so this is no open redirect.
    token = link.split("?")[0]
    swapped = rig.client.get(
        f"{token}?u={quote('https://evil.example.net/', safe='')}",
        headers=PERSON,
        follow_redirects=False,
    )
    assert swapped.status_code == 404
    assert "location" not in swapped.headers
    for bad in ("javascript:alert(1)", "//evil.example.net", "ftp://x.test/file", ""):
        refused = rig.client.get(
            f"{token}?u={quote(bad, safe='')}", headers=PERSON, follow_redirects=False
        )
        assert refused.status_code == 404
    assert await _events(rig) == [("click", False)]


async def test_a_test_email_is_tracked_apart_from_real_results(rig: Rig) -> None:
    lead = await rig.hire("Example Co")
    send = await _send(rig, lead, test=True)
    link = open_url(rig.secrets, API, tenant_id=TENANT, send_id=send).replace(API, "")
    rig.client.get(link, headers=PERSON)
    assert await _events(rig) == [("open", False)]

    rig.use()
    assert await rig.session.scalar(text("SELECT bool_and(is_test) FROM sales_events")) is True
    store = SqlReportStore(rig.session)

    async def rows(include_test: bool) -> list[tuple[int, int]]:
        found = await store.contacts(
            TENANT,
            query="",
            since=None,
            until=None,
            include_test=include_test,
            include_scanners=False,
            limit=10,
            offset=0,
        )
        return [(row.emails_sent, row.opens) for row in found]

    assert await rows(False) == []
    assert await rows(True) == [(1, 1)]
    start, end = utcnow() - timedelta(days=1), utcnow() + timedelta(days=1)
    real = await store.totals(TENANT, start, end, include_scanners=False)
    assert (real.sent, real.opened) == (0, 0)
    tried = await store.totals(TENANT, start, end, include_scanners=False, include_test=True)
    assert (tried.sent, tried.opened) == (1, 1)
    numbers, _, _ = await store.week(TENANT, start, end)
    assert (numbers.sent, numbers.opened) == (0, 0)
    await rig.session.rollback()


async def test_results_are_private_to_the_organization(rig: Rig) -> None:
    lead = await rig.hire("Example Co")
    send = await _send(rig, lead)
    rig.client.get(
        open_url(rig.secrets, API, tenant_id=TENANT, send_id=send).replace(API, ""),
        headers=PERSON,
    )
    rig.use(OTHER)
    store = SqlReportStore(rig.session)
    assert (
        await store.contacts(
            OTHER,
            query="",
            since=None,
            until=None,
            include_test=True,
            include_scanners=True,
            limit=10,
            offset=0,
        )
        == []
    )
    assert (
        await store.count_contacts(OTHER, query="", since=None, until=None, include_test=True) == 0
    )
    totals = await store.totals(
        OTHER, utcnow() - timedelta(days=1), utcnow() + timedelta(days=1), include_scanners=True
    )
    assert (totals.sent, totals.opened) == (0, 0)
    for table in ("sales_events", "sales_sends"):
        assert await rig.session.scalar(text(f"SELECT count(*) FROM {table}")) == 0
    await rig.session.rollback()
    assert await _events(rig) == [("open", False)]
