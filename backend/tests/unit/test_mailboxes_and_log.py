"""Mailboxes an organization sets up, and the integration log.

Mailboxes: checked through the local fake (never Microsoft), with "not set up" when the
platform's app is missing or staff have not allowed the mailbox, a plain-English reason
when it fails, folders to choose from, and no switching on before a good check. The real
Graph probe is checked against a mock transport only.

The log: `outside_call` records the vendor, operation, outcome, time, organization and
request id, never a payload, and never breaks the adapter. All names are invented."""

from __future__ import annotations

import builtins
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
import pytest
import structlog

from connect.integrations.calls import outside_call, use_recorder
from connect.integrations.email.mailbox_probe import FakeMailboxProbe, GraphMailboxProbe
from connect.integrations.ports import MailboxAuthError, OutsideCall
from connect.modules.integrations.application.call_log import CallLogService
from connect.modules.integrations.application.mailboxes import MailboxService
from connect.modules.integrations.domain.call_log import (
    CallFilter,
    LoggedCall,
    LogSettings,
    clean_filter,
)
from connect.modules.integrations.domain.mailboxes import (
    NOT_SET_UP_ALLOWED,
    NOT_SET_UP_APP,
    REFUSED,
    UNREACHABLE,
    Mailbox,
    clean_address,
    clean_folder,
)
from connect.platform.common.errors import (
    ConflictError,
    IntegrationNotConfigured,
    ValidationError,
)

ORG = UUID("11111111-1111-4111-8111-111111111111")
PERSON = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


class MemoryMailboxes:
    def __init__(self) -> None:
        self.rows: dict[UUID, Mailbox] = {}

    async def list(self, tenant_id: UUID) -> builtins.list[Mailbox]:
        return [m for m in self.rows.values() if m.tenant_id == tenant_id]

    async def get(self, tenant_id: UUID, mailbox_id: UUID) -> Mailbox | None:
        found = self.rows.get(mailbox_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save(self, mailbox: Mailbox) -> None:
        self.rows[mailbox.id] = mailbox


class Absent:
    configured = False

    def folders(self, *, mailbox: str) -> list[str]:
        raise IntegrationNotConfigured("not set up")


def _service(probe: object = None, allowed: bool = True) -> MailboxService:
    return MailboxService(
        MemoryMailboxes(),
        probe if probe is not None else FakeMailboxProbe(),  # type: ignore[arg-type]
        lambda _tenant, _address: allowed,
        now=lambda: NOW,
    )


def test_an_address_and_a_folder_are_checked() -> None:
    assert clean_address(" Faxes@Example.TEST ") == "faxes@example.test"
    with pytest.raises(ValidationError, match="email address"):
        clean_address("not an address")
    assert clean_folder("Inbox") == ""
    assert clean_folder("  Faxes   in ") == "Faxes in"


async def test_a_mailbox_is_tested_before_it_is_switched_on() -> None:
    service = _service()
    added = await service.add(
        ORG, purpose="fax", address="faxes@example.test", folder="Faxes", by=PERSON
    )
    assert added.enabled is False and added.check_state == "never"
    with pytest.raises(ConflictError):
        await service.add(ORG, purpose="fax", address="FAXES@example.test", folder="", by=PERSON)
    with pytest.raises(ValidationError, match="test the connection first"):
        await service.switch(ORG, added.id, enabled=True, by=PERSON)
    checked = await service.check(ORG, added.id)
    assert checked.check_state == "ok" and checked.checked_at == NOW
    assert checked.folders == ("Inbox", "Faxes", "Referrals")
    on = await service.switch(ORG, added.id, enabled=True, by=PERSON)
    assert on.enabled
    assert (await service.enabled_for(ORG, "fax")) == on
    assert await service.enabled_for(ORG, "leads") is None
    assert await service.check_all(ORG) == 1


async def test_a_failed_check_says_why_in_plain_words() -> None:
    service = _service()
    refused = await service.add(
        ORG, purpose="intake", address="refused@example.test", folder="", by=PERSON
    )
    down = await service.add(
        ORG, purpose="leads", address="down@example.test", folder="", by=PERSON
    )
    missing = await service.add(
        ORG, purpose="fax", address="faxes@example.test", folder="Nowhere", by=PERSON
    )
    assert (await service.check(ORG, refused.id)).check_problem == REFUSED
    assert (await service.check(ORG, down.id)).check_problem == UNREACHABLE
    folder = await service.check(ORG, missing.id)
    assert folder.check_state == "failed" and '"Nowhere"' in folder.check_problem
    assert folder.folders == ("Inbox", "Faxes", "Referrals")
    fixed = await service.change(ORG, missing.id, folder="Faxes", by=PERSON)
    assert (await service.check(ORG, fixed.id)).check_state == "ok"


async def test_not_set_up_when_the_app_is_missing_or_the_mailbox_not_allowed() -> None:
    no_app = _service(Absent())
    one = await no_app.add(ORG, purpose="fax", address="faxes@example.test", folder="", by=PERSON)
    checked = await no_app.check(ORG, one.id)
    assert (checked.check_state, checked.check_problem) == ("not_set_up", NOT_SET_UP_APP)
    assert no_app.app_set_up is False
    not_allowed = _service(allowed=False)
    two = await not_allowed.add(
        ORG, purpose="fax", address="faxes@example.test", folder="", by=PERSON
    )
    assert (await not_allowed.check(ORG, two.id)).check_problem == NOT_SET_UP_ALLOWED


def test_the_graph_probe_reads_folder_names_only_and_says_not_set_up() -> None:
    seen: list[tuple[str, str]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        if request.url.host == "login.microsoftonline.com":
            return httpx.Response(200, json={"access_token": "made-up", "expires_in": 3600})
        if request.url.path.endswith("/childFolders"):
            return httpx.Response(200, json={"value": [{"displayName": "Faxes"}]})
        return httpx.Response(200, json={"value": [{"displayName": "Inbox"}]})

    probe = GraphMailboxProbe(
        tenant_id="t",
        client_id="c",
        client_secret="s",
        client=httpx.Client(transport=httpx.MockTransport(answer)),
    )
    assert probe.folders(mailbox="faxes@example.test") == ["Inbox", "Faxes"]
    assert {method for method, _path in seen} <= {"GET", "POST"}
    assert all(m == "GET" for m, p in seen if "graph.microsoft.com" not in p and "token" not in p)
    with pytest.raises(IntegrationNotConfigured):
        GraphMailboxProbe(tenant_id="", client_id="", client_secret="").folders(mailbox="a@b.test")

    def refuse(request: httpx.Request) -> httpx.Response:
        if request.url.host == "login.microsoftonline.com":
            return httpx.Response(200, json={"access_token": "made-up", "expires_in": 3600})
        return httpx.Response(403, json={"error": {"code": "ErrorAccessDenied"}})

    refusing = GraphMailboxProbe(
        tenant_id="t",
        client_id="c",
        client_secret="s",
        client=httpx.Client(transport=httpx.MockTransport(refuse)),
    )
    with pytest.raises(MailboxAuthError):
        refusing.folders(mailbox="faxes@example.test")


class Kept:
    def __init__(self) -> None:
        self.calls: list[OutsideCall] = []

    def record(self, call: OutsideCall) -> None:
        self.calls.append(call)


class Broken:
    def record(self, call: OutsideCall) -> None:
        raise RuntimeError("the recorder is broken")


def test_outside_call_records_what_was_called_and_never_a_payload() -> None:
    import connect.platform.persistence.databases  # noqa: F401  # pyright: ignore[reportUnusedImport]
    from connect.platform.tenancy.scope import working_for

    kept = Kept()
    use_recorder(kept)
    try:
        structlog.contextvars.bind_contextvars(request_id="req-1")
        with working_for(ORG), outside_call("microsoft_graph", "mail.read") as note:
            note.status_code = 200
        with pytest.raises(MailboxAuthError), outside_call("microsoft_graph", "mail.read"):
            raise MailboxAuthError("Robin Example's mailbox refused")
        with pytest.raises(IntegrationNotConfigured), outside_call("vapi", "call.start"):
            raise IntegrationNotConfigured("not set up")
        with outside_call("twilio", "text.send") as note:
            note.status_code = 500
    finally:
        structlog.contextvars.unbind_contextvars("request_id")
        use_recorder(None)
    ok, refused, absent, failed = kept.calls
    assert (ok.outcome, ok.tenant_id, ok.correlation_id, ok.status_code) == (
        "ok",
        ORG,
        "req-1",
        200,
    )
    assert (refused.outcome, refused.error_kind, refused.tenant_id) == (
        "refused",
        "MailboxAuthError",
        None,
    )
    assert absent.outcome == "not_set_up"
    assert failed.outcome == "failed"
    assert "Robin" not in json.dumps([str(c) for c in kept.calls])


def test_a_broken_recorder_never_breaks_the_call() -> None:
    use_recorder(Broken())
    try:
        with outside_call("twilio", "text.send"):
            pass
    finally:
        use_recorder(None)


class MemoryLog:
    def __init__(self) -> None:
        self.rows: list[LoggedCall] = []
        self.saved: LogSettings | None = None
        self.pruned: list[tuple[datetime, int]] = []

    async def page(
        self,
        tenant_id: UUID | None,
        found: CallFilter,
        *,
        offset: int,
        limit: int,
        every_tenant: bool = False,
    ) -> tuple[list[LoggedCall], int]:
        rows = [
            r
            for r in self.rows
            if (every_tenant or r.tenant_id == tenant_id)
            and (not found.vendor or r.vendor == found.vendor)
        ]
        return rows[offset : offset + limit], len(rows)

    async def vendors(self, tenant_id: UUID | None, *, every_tenant: bool = False) -> list[str]:
        return sorted({r.vendor for r in self.rows if every_tenant or r.tenant_id == tenant_id})

    async def settings(self, tenant_id: UUID) -> LogSettings | None:
        return self.saved

    async def save_settings(self, settings: LogSettings) -> None:
        self.saved = settings

    async def remove_older(self, now: datetime, default_days: int) -> int:
        self.pruned.append((now, default_days))
        return 0


def _logged(tenant: UUID | None, vendor: str) -> LoggedCall:
    from uuid import uuid4

    return LoggedCall(uuid4(), NOW, tenant, vendor, "op", "ok", 5, "", 200, "")


async def test_an_organization_sees_only_its_calls_and_keeps_them_a_chosen_time() -> None:
    store = MemoryLog()
    store.rows = [_logged(ORG, "twilio"), _logged(None, "vapi"), _logged(PERSON, "vapi")]
    service = CallLogService(store, now=lambda: NOW)
    page = await service.page(ORG, CallFilter(), offset=0, limit=50)
    assert page.total == 1 and page.vendors == ["twilio"]
    every = await service.every_page(None, CallFilter(vendor="vapi"), offset=0, limit=50)
    assert every.total == 2
    assert (await service.settings(ORG)).keep_days == 30
    assert (await service.save_settings(ORG, 90, by=PERSON)).keep_days == 90
    with pytest.raises(ValidationError, match="keep the log for"):
        await service.save_settings(ORG, 3, by=PERSON)
    await service.prune()
    assert store.pruned == [(NOW, 30)]
    with pytest.raises(ValidationError, match="outcome"):
        clean_filter(CallFilter(outcome="maybe"))
    with pytest.raises(ValidationError, match="start comes after"):
        clean_filter(CallFilter(since=NOW, until=NOW - timedelta(days=1)))
