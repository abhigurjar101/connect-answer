# pyright: reportPrivateUsage=false
"""Sam's Brain against PostgreSQL: facts and sources, the monthly limit that two requests
cannot both beat, forgetting a source, and one organization never seeing another's Brain."""

import json

import pytest
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from test_outreach_send_db import NOW, OTHER, OWNER, TENANT, _as_client, _sales, _tenants

from connect.modules.outreach.application.brain import BrainDesk
from connect.modules.outreach.domain.brain import LIMITS
from connect.modules.outreach.infrastructure.repository import (
    SqlAgentStore,
    SqlBrainStore,
    SqlStyleStore,
    SqlUsageStore,
)
from connect.modules.outreach.tests.fakes import FakeWriter
from connect.platform.common.errors import ConflictError

pytestmark = [pytest.mark.integration, pytest.mark.isolation]


def _desk(session: Session, writer: FakeWriter) -> BrainDesk:
    return BrainDesk(
        agents=SqlAgentStore(session),
        brain=SqlBrainStore(session),
        style=SqlStyleStore(session),
        usage=SqlUsageStore(session),
        writer=writer,
        pages=None,
        clock=lambda: NOW,
    )


FACTS = json.dumps(
    [
        {"kind": "about", "text": f"A fact number {number} about the business."}
        for number in range(5)
    ]
)


def test_the_brain_works_against_the_real_database(
    admin_engine: Engine, app_session: Session
) -> None:
    _tenants(admin_engine)
    session = app_session
    _as_client(session)
    _sales(session).hire(OWNER, TENANT, business_name="Example Co")
    session.commit()
    _as_client(session)

    writer = FakeWriter(answers=[FACTS, "We deliver next day."])
    desk = _desk(session, writer)
    learned = desk.learn(TENANT, source="typed", text="Some brochure text to learn from.")
    typed = desk.add_fact(TENANT, kind="offer", text="Next-day delivery on orders before noon.")
    session.commit()
    _as_client(session)

    view = desk.view(TENANT)
    assert len(view.facts) == 6 and view.enough
    assert view.left["learn"] == LIMITS["learn"] - 1
    assert [source.id for source in view.sources] == [learned.source.id]

    assert desk.ask(TENANT, "How fast is delivery?").known
    desk.save_style(TENANT, "Short sentences.")
    session.commit()
    _as_client(session)
    assert desk.view(TENANT).style == "Short sentences."

    # Another organization sees none of it.
    _as_client(session, OTHER)
    assert SqlBrainStore(session).facts(OTHER) == []
    assert SqlBrainStore(session).facts(TENANT) == []
    assert SqlStyleStore(session).get(TENANT) == ""
    assert SqlUsageStore(session).count(TENANT, "2026-11", "learn") == 0
    session.rollback()

    # Forgetting the source takes its facts with it and keeps the typed one.
    _as_client(session)
    desk.forget_source(TENANT, learned.source.id)
    session.commit()
    _as_client(session)
    assert [fact.id for fact in desk.view(TENANT).facts] == [typed.id]


def test_the_monthly_limit_is_counted_by_the_database(
    admin_engine: Engine, app_session: Session
) -> None:
    _tenants(admin_engine)
    _as_client(app_session)
    usage = SqlUsageStore(app_session)
    for _ in range(3):
        assert usage.use(TENANT, "2026-11", "draft", 3)
    assert not usage.use(TENANT, "2026-11", "draft", 3)
    assert usage.count(TENANT, "2026-11", "draft") == 3
    # Another month and another kind start from zero.
    assert usage.use(TENANT, "2026-12", "draft", 3)
    assert usage.use(TENANT, "2026-11", "ask", 3)
    app_session.commit()

    _as_client(app_session, OTHER)
    assert SqlUsageStore(app_session).use(OTHER, "2026-11", "draft", 3)
    app_session.rollback()

    # A desk reads the same count: with the month's drafts used up, the next is refused.
    _as_client(app_session)
    _sales(app_session).hire(OWNER, TENANT, business_name="Example Co")
    desk = _desk(app_session, FakeWriter(answers=["unused"]))
    for number in range(5):
        desk.add_fact(TENANT, kind="about", text=f"Fact {number} about the business.")
    for _ in range(LIMITS["draft"]):
        usage.use(TENANT, "2026-11", "draft", LIMITS["draft"])
    with pytest.raises(ConflictError, match="AI drafts"):
        desk.draft(TENANT, "")
