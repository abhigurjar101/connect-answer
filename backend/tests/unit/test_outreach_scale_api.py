"""Sam at scale over HTTP: a person who belongs to organization A gets nothing from
organization B, even with B's id in the request. The tenant in the path is checked
against the signed-in person before any database is opened."""

from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings

A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
PERSON = UUID("33333333-3333-4333-8333-333333333333")


def _client() -> TestClient:
    app = create_app(Settings(env="local", anthropic_api_key=""))
    principal = Principal(
        user_id=PERSON, email="pat@example.test", kind="client", tenant_ids=frozenset({A})
    )
    app.dependency_overrides[get_principal] = lambda: principal
    return TestClient(app)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "agency-summary"),
        ("GET", "mailboxes"),
        ("GET", "deliverability"),
        ("GET", "booking-webhook"),
        ("POST", "booking-webhook/secret"),
        ("POST", "mailboxes"),
        ("GET", f"campaigns/{A}/experiments"),
        ("POST", f"leads/{A}/meeting"),
    ],
)
def test_another_organizations_id_in_the_path_is_refused(method: str, path: str) -> None:
    with _client() as client:
        answer = client.request(
            method,
            f"/api/v1/tenants/{B}/sales-agent/{path}",
            json={},
            headers={"x-connect-bff": "1"},
        )
    assert answer.status_code == 403
    assert "tenant access denied" in answer.text
