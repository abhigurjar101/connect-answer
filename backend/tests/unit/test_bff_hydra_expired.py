"""A sign-in page left open past Hydra's lifespan is an expired sign-in, not an outage."""

import httpx
import pytest

from connect.hosts.bff.hydra import HydraClient
from connect.platform.common.errors import UnauthorizedError


def _client(status: int) -> HydraClient:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"error": "request_unauthorized"})

    return HydraClient(
        public_url="http://hydra.test",
        admin_url="http://hydra-admin.test",
        client_id="connect-bff",
        client_secret="not-a-secret",
        redirect_uri="http://bff.test/bff/callback",
        client=httpx.Client(transport=httpx.MockTransport(answer)),
    )


@pytest.mark.parametrize("status", [401, 404, 410])
def test_an_expired_login_request_asks_the_person_to_start_again(status: int) -> None:
    with pytest.raises(UnauthorizedError, match="expired"):
        _client(status).accept_login("challenge", subject="s", tenant_key="t", amr=["pwd"])
