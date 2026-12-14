"""Platform base (b): a StaleDataError answers 409 with the envelope code "conflict"."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm.exc import StaleDataError

from connect.hosts.api.errors import install_error_handlers


def test_stale_data_error_is_a_409_conflict_envelope():
    app = FastAPI()
    install_error_handlers(app)

    @app.put("/thing")
    def put_thing() -> None:
        raise StaleDataError("UPDATE statement on table 'thing' expected to update 1 row(s)")

    response = TestClient(app, raise_server_exceptions=False).put("/thing")

    assert response.status_code == 409
    body = response.json()
    assert body["success"] is False
    assert body["status"] == 409
    assert body["code"] == "conflict"
    assert body["error"]["code"] == "conflict"
