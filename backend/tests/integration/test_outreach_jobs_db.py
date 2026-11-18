# pyright: reportPrivateUsage=false
"""The background jobs against PostgreSQL: each one skips an organization that is not paying
for Sam (a lapsed subscription stops sending, reading, reports and AI use at once) and does
its work for one that is."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from test_outreach_brain_http import NOW, A, _hire

from connect.hosts.scheduler import outreach as jobs
from connect.modules.outreach.application.crawler import CrawlDesk
from connect.modules.outreach.application.replies import ReplyDesk
from connect.modules.outreach.application.report import SummaryDesk, WeeklyDesk
from connect.modules.outreach.application.sender import SendDesk
from connect.platform.config.settings import Settings
from connect.platform.persistence.engine import dispose_engine
from connect.platform.security.secrets import generate_key
from testsupport import DatabaseUrls

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

WEDNESDAY = datetime(2026, 11, 18, 15, 0, tzinfo=UTC)


@pytest.fixture
def ready(database_urls: DatabaseUrls, admin_engine: Engine, app_session: Session) -> Settings:
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at, updated_at,"
                " organization_type, lifecycle_status)"
                " VALUES (:id, 'Alpha', 'alpha', false, :now, :now, 'business', 'onboarding')"
            ),
            {"id": A, "now": NOW},
        )
    _hire(app_session, A)
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE sales_agents SET running = true, mode = 'automatic', test_mode = false,"
                " summary = 'daily', report_emails = 'boss@example.com'"
            )
        )
        connection.execute(
            text(
                "INSERT INTO sales_mailboxes (tenant_id, client_id, client_secret_sealed,"
                " refresh_token_sealed, address, state, pending_hash, can_read, updated_at)"
                " VALUES (:t, 'id.apps.googleusercontent.com', 'x', 'y', 'pat@example.com',"
                " 'connected', '', true, :now)"
            ),
            {"t": A, "now": NOW},
        )
        connection.execute(
            text(
                "INSERT INTO sales_brain_crawls (id, tenant_id, url, status, pages_found,"
                " pages_read, facts_added, error, created_at) VALUES (gen_random_uuid(), :t,"
                " 'https://x.test/',"
                " 'queued', 0, 0, 0, '', now() - interval '1 hour')"
            ),
            {"t": A},
        )
    dispose_engine()
    yield_settings = Settings(
        env="local",
        database_url=database_urls.app,
        secret_key=generate_key(),
        api_public_url="https://api.example.test",
        web_base_url="https://app.example.test",
        cors_origins="https://app.example.test",
    )
    return yield_settings


def _jobs() -> list[tuple[str, Callable[[Settings], int], type, str]]:
    return [
        ("sending", jobs.send_outreach, SendDesk, "run_automatic"),
        ("replies", jobs.read_replies, ReplyDesk, "check"),
        ("summaries", jobs.send_summaries, SummaryDesk, "send"),
        ("weekly reports", jobs.write_weekly_reports, WeeklyDesk, "write_last_week"),
        ("website reads", jobs.run_crawls, CrawlDesk, "run"),
    ]


@pytest.mark.parametrize("index", range(5))
def test_each_job_skips_an_organization_that_is_not_paying_and_serves_one_that_is(
    ready: Settings, monkeypatch: pytest.MonkeyPatch, index: int
) -> None:
    label, job, desk, method = _jobs()[index]
    seen: list[Any] = []

    def spy(self: Any, *args: Any, **kwargs: Any) -> None:
        seen.append(args)

    monkeypatch.setattr(desk, method, spy)
    monkeypatch.setattr(jobs, "utcnow", lambda: WEDNESDAY)

    monkeypatch.setattr(jobs, "has_employee", lambda _s, _t, _k: False)
    job(ready)
    assert seen == [], f"{label} ran for an organization that is not paying"

    monkeypatch.setattr(jobs, "has_employee", lambda _s, _t, _k: True)
    job(ready)
    assert seen, f"{label} did not run for an organization that is paying"
    assert A in [arg for args in seen for arg in args if isinstance(arg, UUID)]
