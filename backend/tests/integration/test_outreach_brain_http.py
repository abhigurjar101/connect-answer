# pyright: reportPrivateUsage=false
"""Every Brain route over real HTTP with real databases, one per organization.

Signed in with the local development headers, with the AI and the web pages replaced by
fakes. Each route is tried with good input and with the ways people get it wrong: not
signed in, someone else's organization, not paying, not hired, bad values, duplicates, the
AI being down or switched off, and the monthly limits.
"""

import json
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from connect.hosts.api.app import create_app
from connect.integrations.ports import PageText
from connect.modules.outreach.application.desk import Actor, SalesDesk
from connect.modules.outreach.domain.brain import LIMITS
from connect.modules.outreach.infrastructure.repository import (
    SqlAgentStore,
    SqlFollowUpStore,
    SqlGroupStore,
    SqlLeadStore,
    SqlMailboxStore,
    SqlTemplateStore,
    SqlUsageStore,
)
from connect.modules.outreach.tests.fakes import FakePages, FakeWriter
from connect.platform.persistence.databases import set_databases
from connect.platform.persistence.engine import dispose_engine
from connect.platform.security.secrets import generate_key
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

NOW = datetime(2026, 11, 17, 15, 0, tzinfo=UTC)
A = UUID("11111111-1111-4111-8111-111111111111")
B = UUID("22222222-2222-4222-8222-222222222222")
NOT_HIRED = UUID("99999999-9999-4999-8999-999999999999")
USER = UUID("33333333-3333-4333-8333-333333333333")
SITE = "https://acme-dental.test"

FIVE = [
    {"kind": "about", "text": "We make office supplies for small dental clinics."},
    {"kind": "offer", "text": "Next-day delivery on orders placed before noon."},
    {"kind": "proof", "text": "Over 200 clinics reorder from us every month."},
    {"kind": "faq", "text": "Returns are free within thirty days of delivery."},
    {"kind": "audience", "text": "Practice managers who buy supplies for their team."},
]
PROFILE = json.dumps(
    {
        "name": "Acme Dental Supply",
        "summary": "Acme sells dental supplies to small clinics.",
        "owner": {"name": "Maria Lopez", "role": "Owner"},
        "team": [{"name": "Sam Patel", "role": "Sales lead"}],
        "contact": {"emails": ["hello@acme-dental.test"], "phones": ["410-555-0100"]},
        "pricing": ["Starter box: $49 a month"],
    }
)
CRAWL_FACTS = json.dumps(
    [
        {"kind": "offer", "text": "The Starter box costs $49 a month."},
        {"kind": "how", "text": "Orders ship the next business day."},
    ]
)


class Rig:
    def __init__(
        self, client: TestClient, tenant_dbs: TenantDatabases, writer: FakeWriter, pages: FakePages
    ):
        self.client = client
        self.tenant_dbs = tenant_dbs
        self.writer = writer
        self.pages = pages
        self.role = "owner"
        self.paid = True

    @property
    def role(self) -> str | None:
        return self._role

    @role.setter
    def role(self, value: str | None) -> None:
        """The person's role, in the control plane fake and in every organization's own
        database, where the route permission check reads it."""
        self._role = value
        for tenant in (A, B, NOT_HIRED):
            self.tenant_dbs.set_role(tenant, USER, value)

    def call(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        tenant: UUID = A,
        kind: str = "client",
        allowed: UUID | None = None,
        signed_in: bool = True,
    ) -> Any:
        headers: dict[str, str] = {}
        if signed_in:
            headers = {
                "x-connect-dev-kind": kind,
                "x-connect-dev-user-id": str(USER),
                "x-connect-dev-email": "pat@example.com",
                "x-connect-dev-tenant-ids": str(allowed or tenant),
            }
        return self.client.request(
            method, f"/api/v1/tenants/{tenant}/sales-agent{path}", json=body, headers=headers
        )

    def get(self, path: str, **kw: Any) -> Any:
        return self.call("GET", path, **kw)

    def post(self, path: str, body: Any = None, **kw: Any) -> Any:
        return self.call("POST", path, body, **kw)

    def put(self, path: str, body: Any = None, **kw: Any) -> Any:
        return self.call("PUT", path, body, **kw)

    def delete(self, path: str, **kw: Any) -> Any:
        return self.call("DELETE", path, **kw)

    def facts(self, **kw: Any) -> list[dict[str, Any]]:
        return self.get("/brain", **kw).json()["facts"]

    def left(self, kind: str) -> int:
        return int(self.get("/brain").json()["left"][kind])

    def add(self, text_: str, kind: str = "other", **kw: Any) -> Any:
        return self.post("/brain/facts", {"kind": kind, "text": text_}, **kw)

    def teach_five(self) -> None:
        for item in FIVE:
            assert self.add(item["text"], item["kind"]).status_code == 201


async def _hire(tenant_dbs: TenantDatabases, tenant: UUID) -> None:
    async with tenant_dbs.session(tenant) as session:
        await SalesDesk(
            agents=SqlAgentStore(session),
            leads=SqlLeadStore(session),
            templates=SqlTemplateStore(session),
            mailboxes=SqlMailboxStore(session),
            follow_ups=SqlFollowUpStore(session),
            groups=SqlGroupStore(session),
            clock=lambda: NOW,
        ).hire(Actor(user_id=USER, administrator=True), tenant, business_name="Example Co")
        await session.commit()


@pytest.fixture
async def rig(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> AsyncIterator[Rig]:
    with admin_engine.begin() as connection:
        for tenant, slug in ((A, "alpha"), (B, "beta"), (NOT_HIRED, "gamma")):
            connection.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                    " updated_at, organization_type, lifecycle_status)"
                    " VALUES (:id, :name, :slug, false, :now, :now, 'business', 'onboarding')"
                ),
                {"id": tenant, "name": slug.title(), "slug": slug, "now": NOW},
            )
    tenant_dbs.provision_all()
    await _hire(tenant_dbs, A)
    await _hire(tenant_dbs, B)
    dispose_engine()
    await set_databases(None)
    app = create_app(
        database_urls.settings(
            auth_dev_bypass=True,
            secret_key=generate_key(),
            api_public_url="https://api.example.test",
            web_base_url="https://app.example.test",
            cors_origins="https://app.example.test",
        )
    )
    writer = FakeWriter()
    pages = FakePages()
    state: dict[str, Rig] = {}

    async def role(_s: Any, _t: Any, _u: Any) -> str | None:
        return state["rig"].role

    async def paid(_s: Any, _t: Any, _k: Any) -> bool:
        return state["rig"].paid

    app.state.outreach = replace(
        app.state.outreach,
        writer=writer,
        pages=pages,
        member_role=role,
        has_employee=paid,
    )
    state["rig"] = Rig(TestClient(app), tenant_dbs, writer, pages)
    try:
        yield state["rig"]
    finally:
        dispose_engine()


def _site(pages: FakePages) -> None:
    def page(path: str, title: str, body: str, *links: str) -> PageText:
        url = f"{SITE}{path}"
        return PageText(url=url, title=title, text=body, links=tuple(f"{SITE}{x}" for x in links))

    pages.pages.update(
        {
            f"{SITE}/": page(
                "/", "Acme Dental", "Dental supplies for clinics.", "/about", "/pricing"
            ),
            f"{SITE}/about": page(
                "/about",
                "About",
                "Founded in 2009 by Dr. Maria Lopez, owner. " + "We serve clinics. " * 40,
            ),
            f"{SITE}/pricing": page("/pricing", "Pricing", "Starter box: $49 a month."),
            f"{SITE}/robots.txt": PageText(url=f"{SITE}/robots.txt", title="", text=""),
        }
    )


# Who may use it


def test_a_signed_out_caller_and_the_wrong_callers_are_refused(rig: Rig) -> None:
    assert rig.get("/brain", signed_in=False).status_code == 401
    assert rig.get("/brain", kind="staff").status_code == 403
    # Signed in, but for another organization.
    assert rig.get("/brain", tenant=A, allowed=B).status_code == 403


def test_every_brain_route_refuses_an_organization_that_is_not_paying(rig: Rig) -> None:
    rig.paid = False
    fact = "00000000-0000-4000-8000-000000000001"
    calls = [
        ("GET", "/brain", None),
        ("POST", "/brain/facts", {"kind": "about", "text": "A fact about the business."}),
        ("PUT", f"/brain/facts/{fact}", {"kind": "about", "text": "A fact about the business."}),
        ("DELETE", f"/brain/facts/{fact}", None),
        ("POST", "/brain/learn", {"source": "typed", "text": "Something to learn from."}),
        ("DELETE", f"/brain/sources/{fact}", None),
        ("POST", "/brain/ask", {"question": "Hello?"}),
        ("POST", "/brain/crawl", {"url": SITE}),
        ("GET", "/brain/profile", None),
        ("GET", "/style", None),
        ("PUT", "/style", {"rules": "Be brief."}),
        ("POST", "/style/learn", {"samples": "x" * 300}),
        ("POST", "/email/draft", {"goal": ""}),
    ]
    for method, path, body in calls:
        answer = rig.call(method, path, body)
        assert answer.status_code == 403, (method, path, answer.status_code)
        assert "hire Sam" in answer.json()["error"]["message"]


def test_someone_who_is_not_in_the_organization_is_refused_and_a_member_is_welcome(
    rig: Rig,
) -> None:
    rig.role = None
    assert rig.get("/brain").status_code == 403
    rig.role = "member"
    assert rig.add("A fact a team member typed in.").status_code == 201


def test_an_organization_that_has_not_set_sam_up_is_told_to_first(rig: Rig) -> None:
    answer = rig.get("/brain", tenant=NOT_HIRED)
    assert answer.status_code == 409
    assert "hire Sam" in answer.json()["error"]["message"]


# Facts


def test_facts_can_be_added_listed_edited_and_removed(rig: Rig) -> None:
    first = rig.post("/brain/facts", {"kind": "offer", "text": "  Next-day   delivery. "})
    assert first.status_code == 201
    fact = first.json()
    assert (fact["kind"], fact["text"], fact["pinned"]) == ("offer", "Next-day delivery.", False)

    odd = rig.post("/brain/facts", {"kind": "nonsense", "text": "Something else entirely."})
    assert odd.json()["kind"] == "other"
    pinned = rig.post("/brain/facts", {"kind": "about", "text": "A pinned fact.", "pinned": True})
    assert pinned.json()["pinned"] is True

    brain = rig.get("/brain").json()
    assert len(brain["facts"]) == 3
    assert brain["used"] == sum(len(item["text"]) for item in brain["facts"])
    assert brain["enough"] is False
    assert "team" in brain["kinds"] and "contact" in brain["kinds"]

    edited = rig.put(
        f"/brain/facts/{fact['id']}", {"kind": "proof", "text": "Next-day delivery, free."}
    )
    assert edited.status_code == 200
    assert (edited.json()["kind"], edited.json()["text"]) == ("proof", "Next-day delivery, free.")

    assert rig.delete(f"/brain/facts/{fact['id']}").status_code == 204
    assert len(rig.facts()) == 2
    # Removing it again is harmless.
    assert rig.delete(f"/brain/facts/{fact['id']}").status_code == 204


def test_the_same_fact_is_never_stored_twice_even_when_edited_into_another(rig: Rig) -> None:
    one = rig.add("Returns are free within thirty days.").json()
    assert rig.add("returns are FREE within   thirty days.").status_code == 409
    two = rig.add("Delivery takes one business day.").json()
    clash = rig.put(
        f"/brain/facts/{two['id']}", {"kind": "faq", "text": "Returns are free within thirty days."}
    )
    assert clash.status_code == 409
    assert "already knows" in clash.json()["error"]["message"]
    # Editing a fact without changing its words is fine.
    same = rig.put(
        f"/brain/facts/{one['id']}", {"kind": "faq", "text": "Returns are free within thirty days."}
    )
    assert same.status_code == 200 and same.json()["kind"] == "faq"
    assert len(rig.facts()) == 2


def test_bad_facts_are_refused_with_a_reason(rig: Rig) -> None:
    assert rig.add("   ").status_code == 400
    too_long = rig.add("x" * 601)
    assert too_long.status_code == 400 and "600" in too_long.json()["error"]["message"]
    assert rig.add("x" * 2001).status_code == 400
    assert rig.post("/brain/facts", {"kind": "about"}).status_code == 400
    unknown = rig.put(
        "/brain/facts/00000000-0000-4000-8000-0000000000aa",
        {"kind": "about", "text": "Anything at all."},
    )
    assert unknown.status_code == 404
    assert (
        rig.put("/brain/facts/not-an-id", {"kind": "about", "text": "Anything at all."}).status_code
        == 400
    )
    assert rig.facts() == []


async def test_one_organization_cannot_see_or_change_anothers_facts(rig: Rig) -> None:
    mine = rig.add("Only organization Alpha should ever see this.").json()
    assert rig.facts(tenant=B) == []
    assert rig.get("/brain", tenant=B).json()["used"] == 0
    # Beta tries Alpha's fact id on its own route: not found, nothing changes.
    stolen = rig.put(
        f"/brain/facts/{mine['id']}", {"kind": "about", "text": "Changed by Beta."}, tenant=B
    )
    assert stolen.status_code == 404
    assert rig.delete(f"/brain/facts/{mine['id']}", tenant=B).status_code == 204
    assert [item["text"] for item in rig.facts()] == [
        "Only organization Alpha should ever see this."
    ]
    # And a Beta caller cannot use Alpha's route.
    assert rig.get("/brain", tenant=A, allowed=B).status_code == 403
    # Beta's own database never held the fact.
    async with rig.tenant_dbs.session(B) as session:
        assert await session.scalar(text("SELECT count(*) FROM sales_brain_facts")) == 0


# Teaching


def test_teaching_from_text_a_file_and_a_page(rig: Rig) -> None:
    rig.writer.answers = [json.dumps(FIVE)]
    taught = rig.post(
        "/brain/learn", {"source": "typed", "text": "Our brochure. " * 5, "label": "Brochure"}
    )
    assert taught.status_code == 200
    body = taught.json()
    assert (body["added"], body["dropped"], body["used_ai"]) == (5, 0, True)
    assert body["source"]["label"] == "Brochure"
    brain = rig.get("/brain").json()
    assert brain["enough"] is True
    assert brain["left"]["learn"] == LIMITS["learn"] - 1
    assert [item["label"] for item in brain["sources"]] == ["Brochure"]

    # A file the browser read.
    rig.writer.answers = [
        json.dumps([{"kind": "how", "text": "Orders ship the next business day."}])
    ]
    filed = rig.post(
        "/brain/learn",
        {"source": "document", "text": "Shipping policy text.", "label": "policy.txt"},
    )
    assert filed.json()["source"]["kind"] == "document"

    # One web page.
    rig.pages.pages[f"{SITE}/faq"] = PageText(
        url=f"{SITE}/faq", title="FAQ", text="We accept cards."
    )
    rig.writer.answers = [
        json.dumps([{"kind": "faq", "text": "We accept all major credit cards."}])
    ]
    paged = rig.post("/brain/learn", {"source": "website", "url": f"{SITE}/faq"})
    assert paged.status_code == 200 and paged.json()["source"]["label"] == "FAQ"


def test_teaching_that_goes_wrong_says_why_and_leaves_nothing_behind(rig: Rig) -> None:
    # The same facts twice: nothing new, so no empty source is created.
    rig.writer.answers = [json.dumps(FIVE), json.dumps(FIVE)]
    assert (
        rig.post("/brain/learn", {"source": "typed", "text": "First time through."}).status_code
        == 200
    )
    again = rig.post("/brain/learn", {"source": "typed", "text": "Second time through."})
    assert again.status_code == 400 and "already knew" in again.json()["error"]["message"]
    assert len(rig.get("/brain").json()["sources"]) == 1

    # The model returns rubbish.
    rig.writer.answers = ["I cannot help with that."]
    junk = rig.post("/brain/learn", {"source": "typed", "text": "Some other material."})
    assert junk.status_code == 400
    assert len(rig.facts()) == 5

    # Nothing to learn from, too long, and a page that cannot be opened.
    assert rig.post("/brain/learn", {"source": "typed", "text": "   "}).status_code == 400
    assert rig.post("/brain/learn", {"source": "typed", "text": "x" * 60_001}).status_code == 400
    assert rig.post("/brain/learn", {"source": "typed", "text": "x" * 30_001}).status_code == 400
    unreachable = rig.post("/brain/learn", {"source": "website", "url": "https://nowhere.test/"})
    assert (
        unreachable.status_code == 400
        and "could not open" in unreachable.json()["error"]["message"]
    )
    assert rig.post("/brain/learn", {"source": "sideways", "text": "x"}).status_code == 400


def test_the_ai_being_down_is_explained_and_does_not_use_up_the_month(rig: Rig) -> None:
    before = rig.left("learn")
    rig.writer.error = "The AI service is busy. Try again in a minute."
    busy = rig.post("/brain/learn", {"source": "typed", "text": "Something to learn from."})
    assert busy.status_code == 503 and "busy" in busy.json()["error"]["message"]
    assert rig.left("learn") == before


def test_without_an_ai_key_text_is_split_by_paragraph_and_the_rest_says_so(rig: Rig) -> None:
    rig.client.app.state.outreach = replace(rig.client.app.state.outreach, writer=None)  # type: ignore[attr-defined]
    assert rig.get("/brain").json()["ai_available"] is False
    taught = rig.post(
        "/brain/learn",
        {
            "source": "typed",
            "text": "We make office supplies for clinics.\n\nWe deliver the next day, always.",
        },
    )
    assert taught.json()["used_ai"] is False and taught.json()["added"] == 2
    assert rig.post("/brain/ask", {"question": "How fast?"}).status_code == 503
    assert rig.post("/style/learn", {"samples": "x" * 300}).status_code == 503
    assert rig.post("/email/draft", {"goal": ""}).status_code == 409  # needs five facts first


def test_forgetting_a_source_forgets_its_facts_and_keeps_typed_ones(rig: Rig) -> None:
    rig.writer.answers = [json.dumps(FIVE)]
    source = rig.post("/brain/learn", {"source": "typed", "text": "Brochure text here."}).json()[
        "source"
    ]
    rig.add("A fact typed in by hand directly.")
    assert len(rig.facts()) == 6
    assert rig.delete(f"/brain/sources/{source['id']}").status_code == 204
    assert [item["text"] for item in rig.facts()] == ["A fact typed in by hand directly."]
    assert rig.get("/brain").json()["sources"] == []


# Asking


def test_asking_sam(rig: Rig) -> None:
    # Nothing known yet: an honest answer, and the AI is not even asked.
    empty = rig.post("/brain/ask", {"question": "How fast is delivery?"})
    assert empty.json() == {"answer": "I don't know yet.", "known": False}
    assert rig.writer.asked == []

    rig.teach_five()
    rig.writer.answers = ["We deliver the next day if you order before noon.", "I don't know yet."]
    yes = rig.post("/brain/ask", {"question": "How fast is delivery?"}).json()
    assert yes["known"] is True and "next day" in yes["answer"]
    no = rig.post("/brain/ask", {"question": "Do you ship to Mars?"}).json()
    assert no == {"answer": "I don't know yet.", "known": False}
    system = rig.writer.asked[0][0]
    assert "Next-day delivery" in system and "ONLY the FACTS" in system

    assert rig.post("/brain/ask", {"question": "   "}).status_code == 400
    assert rig.post("/brain/ask", {"question": "x" * 501}).status_code == 400
    assert rig.post("/brain/ask", {"question": "y" * 2001}).status_code == 400
    assert rig.post("/brain/ask", {}).status_code == 400


async def test_asking_when_the_ai_is_down_or_the_month_is_used_up(rig: Rig) -> None:
    rig.teach_five()
    before = rig.left("ask")
    rig.writer.error = "The AI service did not answer. Try again in a minute."
    assert rig.post("/brain/ask", {"question": "Anything?"}).status_code == 503
    assert rig.left("ask") == before

    rig.writer.error = ""
    period = datetime.now(UTC).strftime("%Y-%m")
    async with rig.tenant_dbs.session(A) as session:
        usage = SqlUsageStore(session)
        for _ in range(LIMITS["ask"]):
            await usage.use(A, period, "ask", LIMITS["ask"])
        await session.commit()
    spent = rig.post("/brain/ask", {"question": "One too many?"})
    assert spent.status_code == 409 and "most questions" in spent.json()["error"]["message"]
    assert rig.left("ask") == 0


# Style and drafting


def test_style_rules_and_learning_them(rig: Rig) -> None:
    assert rig.get("/style").json() == {"rules": ""}
    saved = rig.put("/style", {"rules": "  Be brief.  \n\n  Be kind. "})
    assert saved.json() == {"rules": "Be brief.\nBe kind."}
    assert rig.get("/style").json()["rules"] == "Be brief.\nBe kind."
    assert rig.put("/style", {"rules": "x\n" * 1000}).status_code == 400
    assert rig.put("/style", {"rules": "z" * 5001}).status_code == 400

    assert rig.post("/style/learn", {"samples": "too short"}).status_code == 400
    assert rig.post("/style/learn", {"samples": "e" * 8001}).status_code == 400
    rig.writer.answers = ["- Short sentences.\n- Plain words, no jargon.\n- Sign off: Pat"]
    learned = rig.post("/style/learn", {"samples": "Hi Sam, thanks for the note. " * 15})
    assert learned.json()["rules"].splitlines() == [
        "Short sentences.",
        "Plain words, no jargon.",
        "Sign off: Pat",
    ]
    rig.writer.answers = ["nothing usable"]
    assert (
        rig.post("/style/learn", {"samples": "Hi Sam, thanks for the note. " * 15}).status_code
        == 400
    )


def test_the_draft_needs_enough_facts_and_is_checked_before_it_is_shown(rig: Rig) -> None:
    refused = rig.post("/email/draft", {"goal": ""})
    assert refused.status_code == 409 and "at least 5" in refused.json()["error"]["message"]

    rig.teach_five()
    rig.put("/style", {"rules": "Short sentences."})
    rig.writer.answers = [
        json.dumps(
            {
                "subject": "A quick question, {{firstName}}",
                "body": "Hi {{firstName}},\n\nWe deliver the next day.\n\n{{senderName}}",
            }
        )
    ]
    draft = rig.post("/email/draft", {"goal": "Offer a call"})
    assert draft.status_code == 200
    assert draft.json()["subject"] == "A quick question, {{firstName}}"
    assert draft.json()["left"] == LIMITS["draft"] - 1
    system, user = rig.writer.asked[-1]
    assert "Short sentences." in system and "Next-day delivery" in system and user == "Offer a call"

    # A draft that invents a blank, or is not JSON, is refused rather than shown.
    rig.writer.answers = [json.dumps({"subject": "Hi", "body": "Hi {{nickname}}, hello there."})]
    assert rig.post("/email/draft", {"goal": ""}).status_code == 400
    rig.writer.answers = ["not json"]
    assert rig.post("/email/draft", {"goal": ""}).status_code == 400
    assert rig.post("/email/draft", {"goal": "g" * 301}).status_code == 400
    assert rig.post("/email/draft", {"goal": "g" * 1001}).status_code == 400


# Reading the whole website


def test_reading_the_whole_website(rig: Rig) -> None:
    _site(rig.pages)
    assert rig.get("/brain/profile").json()["found"] is False
    rig.writer.answers = [PROFILE, CRAWL_FACTS]
    started = rig.post("/brain/crawl", {"url": "acme-dental.test"})
    assert started.status_code == 202
    assert started.json()["status"] == "queued"

    # The read ran in the background, right after the answer.
    profile = rig.get("/brain/profile").json()
    assert profile["found"] is True
    assert profile["owner"] == {"name": "Maria Lopez", "role": "Owner"}
    assert profile["team"] == [{"name": "Sam Patel", "role": "Sales lead"}]
    assert profile["pricing"] == ["Starter box: $49 a month"]
    assert "hello@acme-dental.test" in profile["emails"]
    latest = profile["crawls"][0]
    assert (latest["status"], latest["pages_read"]) == ("done", 3)
    assert latest["facts_added"] > 0 and latest["error"] == ""
    texts = [item["text"] for item in rig.facts()]
    assert "Maria Lopez, Owner, leads Acme Dental Supply." in texts
    assert "Orders ship the next business day." in texts
    sources = rig.get("/brain").json()["sources"]
    assert sources[0]["kind"] == "website" and "acme-dental.test" in sources[0]["label"]


def test_reading_again_learns_only_what_changed_and_forgetting_lets_it_relearn(rig: Rig) -> None:
    _site(rig.pages)
    rig.writer.answers = [PROFILE, CRAWL_FACTS]
    rig.post("/brain/crawl", {"url": SITE})
    first = len(rig.facts())

    asked = len(rig.writer.asked)
    rig.post("/brain/crawl", {"url": SITE})
    assert rig.get("/brain/profile").json()["crawls"][0]["facts_added"] == 0
    assert len(rig.writer.asked) == asked
    assert len(rig.facts()) == first

    # A person deletes a fact from the read: it does not come back by itself.
    gone = next(item for item in rig.facts() if item["text"].startswith("Orders ship"))
    rig.delete(f"/brain/facts/{gone['id']}")
    rig.post("/brain/crawl", {"url": SITE})
    assert all(not item["text"].startswith("Orders ship") for item in rig.facts())

    # Forgetting the whole website and reading again brings everything back.
    source = next(item for item in rig.get("/brain").json()["sources"] if item["kind"] == "website")
    rig.delete(f"/brain/sources/{source['id']}")
    assert rig.facts() == []
    rig.writer.answers = [PROFILE, CRAWL_FACTS]
    rig.post("/brain/crawl", {"url": SITE})
    assert len(rig.facts()) == first


def test_a_read_that_cannot_work_says_why(rig: Rig) -> None:
    bad = rig.post("/brain/crawl", {"url": "not a site"})
    assert bad.status_code == 400
    assert rig.post("/brain/crawl", {"url": ""}).status_code == 400
    assert rig.post("/brain/crawl", {"url": "u" * 501}).status_code == 400
    assert rig.post("/brain/crawl", {}).status_code == 400

    started = rig.post("/brain/crawl", {"url": "https://nowhere.test"})
    assert started.status_code == 202
    latest = rig.get("/brain/profile").json()["crawls"][0]
    assert latest["status"] == "failed" and "could not open" in latest["error"]
    assert rig.get("/brain/profile").json()["found"] is False


async def test_only_one_read_at_a_time(rig: Rig) -> None:
    _site(rig.pages)
    async with rig.tenant_dbs.session(A) as session:
        await session.execute(
            text(
                "INSERT INTO sales_brain_crawls (id, tenant_id, url, status, pages_found,"
                " pages_read, facts_added, error, created_at) VALUES (gen_random_uuid(), :t,"
                " :u, 'running', 0, 0, 0, '', now())"
            ),
            {"t": A, "u": SITE},
        )
        await session.commit()
    busy = rig.post("/brain/crawl", {"url": SITE})
    assert busy.status_code == 409 and "already reading" in busy.json()["error"]["message"]
    # Another organization is not held up by it.
    assert rig.post("/brain/crawl", {"url": SITE}, tenant=B).status_code == 202


def test_the_website_read_works_without_an_ai_key(rig: Rig) -> None:
    _site(rig.pages)
    rig.client.app.state.outreach = replace(rig.client.app.state.outreach, writer=None)  # type: ignore[attr-defined]
    assert rig.post("/brain/crawl", {"url": SITE}).status_code == 202
    profile = rig.get("/brain/profile").json()
    assert profile["crawls"][0]["status"] == "done"
    assert "hello@acme-dental.test" in profile["emails"] or profile["found"] is True
    assert "your prices" in profile["missing"]


async def test_the_profile_and_reads_belong_to_one_organization(rig: Rig) -> None:
    _site(rig.pages)
    rig.writer.answers = [PROFILE, CRAWL_FACTS]
    rig.post("/brain/crawl", {"url": SITE})
    other = rig.get("/brain/profile", tenant=B).json()
    assert other["found"] is False and other["crawls"] == []
    assert rig.facts(tenant=B) == []
    async with rig.tenant_dbs.session(B) as session:
        for table in ("sales_brain_crawls", "sales_business_profiles", "sales_brain_pages"):
            assert await session.scalar(text(f"SELECT count(*) FROM {table}")) == 0
