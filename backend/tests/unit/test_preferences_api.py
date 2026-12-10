"""A person's own preferences and the organization's defaults: the `ui` key (new or classic),
what applies when nobody chose, who may set the defaults, and the HTTP routes."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.identity.api.preference_routes import (
    PreferenceCaller,
    get_preference_caller,
)
from connect.modules.identity.application.preferences import Preferences
from connect.modules.identity.domain.preferences import Preference, check
from connect.platform.common.errors import PermissionDeniedError, ValidationError
from connect.platform.config.settings import Settings

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
USER = UUID("33333333-3333-4333-8333-333333333333")
OTHER = UUID("33333333-3333-4333-8333-333333333334")


class MemoryStore:
    def __init__(self) -> None:
        self.people: dict[UUID, dict[str, str]] = {}
        self.defaults: dict[str, str] = {}
        self.set_by: UUID | None = None

    async def person(self, user_id: UUID) -> dict[str, str]:
        return dict(self.people.get(user_id, {}))

    async def organization(self) -> dict[str, str]:
        return dict(self.defaults)

    async def set_person(
        self, user_id: UUID, key: str, value: str | None, *, now: datetime
    ) -> None:
        mine = self.people.setdefault(user_id, {})
        if value is None:
            mine.pop(key, None)
        else:
            mine[key] = value

    async def set_organization(
        self, key: str, value: str | None, *, by: UUID, now: datetime
    ) -> None:
        self.set_by = by
        if value is None:
            self.defaults.pop(key, None)
        else:
            self.defaults[key] = value


def _ui(found: list[Preference]) -> Preference:
    return next(item for item in found if item.key == "ui")


def test_only_known_keys_and_values_are_kept() -> None:
    assert check("ui", "classic") == "classic"
    with pytest.raises(ValidationError, match="ui must be one of"):
        check("ui", "retro")
    with pytest.raises(ValidationError, match="unknown preference"):
        check("colour", "blue")


def test_the_person_then_the_organization_then_the_platform() -> None:
    assert Preference("ui", None, None).effective == "new"
    assert Preference("ui", None, "classic").effective == "classic"
    assert Preference("ui", "new", "classic").effective == "new"


async def test_a_person_chooses_and_clears_their_own_look() -> None:
    store = MemoryStore()
    preferences = Preferences(store=store, clock=lambda: NOW)
    assert _ui(await preferences.read(USER)).effective == "new"

    chosen = _ui(await preferences.choose(USER, {"ui": "classic"}))
    assert (chosen.chosen, chosen.effective) == ("classic", "classic")
    # Another person is untouched.
    assert _ui(await preferences.read(OTHER)).chosen is None

    cleared = _ui(await preferences.choose(USER, {"ui": None}))
    assert (cleared.chosen, cleared.effective) == (None, "new")
    with pytest.raises(ValidationError):
        await preferences.choose(USER, {"ui": "retro"})


async def test_only_an_owner_or_admin_sets_the_organization_default() -> None:
    store = MemoryStore()
    preferences = Preferences(store=store, clock=lambda: NOW)
    with pytest.raises(PermissionDeniedError):
        await preferences.set_defaults(USER, "member", {"ui": "classic"})
    assert store.defaults == {}

    await preferences.set_defaults(USER, "admin", {"ui": "classic"})
    assert store.set_by == USER
    # Someone who never chose follows the default; someone who chose keeps their choice.
    assert _ui(await preferences.read(OTHER)).effective == "classic"
    await preferences.choose(USER, {"ui": "new"})
    assert _ui(await preferences.read(USER)).effective == "new"


class Rig:
    def __init__(self, role: str = "member") -> None:
        self.store = MemoryStore()
        self.app = create_app(Settings(env="local", auth_dev_bypass=True, anthropic_api_key=""))
        self.role = role

        async def caller() -> Any:
            yield PreferenceCaller(
                user_id=USER,
                role=self.role,
                preferences=Preferences(store=self.store, clock=lambda: NOW),
            )

        self.app.dependency_overrides[get_preference_caller] = caller
        self.client = TestClient(self.app)

    def call(self, method: str, path: str, body: Any = None) -> Any:
        headers = {"origin": "http://localhost:5173", "X-Connect-Bff": "1"}
        return self.client.request(method, f"/api/v1{path}", json=body, headers=headers)


def test_the_routes_read_and_save_a_persons_look() -> None:
    rig = Rig()
    found = rig.call("GET", "/me/preferences")
    assert found.status_code == 200
    assert found.json() == {
        "preferences": [
            {"key": "ui", "chosen": None, "organization_default": None, "effective": "new"}
        ],
        "can_set_defaults": False,
    }

    saved = rig.call("PUT", "/me/preferences", {"ui": "classic"})
    assert saved.status_code == 200
    assert saved.json()["preferences"][0]["effective"] == "classic"
    assert rig.store.people[USER] == {"ui": "classic"}

    # A key left out is unchanged; null clears it.
    assert rig.call("PUT", "/me/preferences", {}).json()["preferences"][0]["chosen"] == "classic"
    assert (
        rig.call("PUT", "/me/preferences", {"ui": None}).json()["preferences"][0]["chosen"] is None
    )

    assert rig.call("PUT", "/me/preferences", {"ui": "retro"}).status_code == 400


def test_the_organization_default_needs_an_owner_or_admin() -> None:
    member = Rig("member")
    assert member.call("PUT", "/me/preferences/organization", {"ui": "classic"}).status_code == 403

    admin = Rig("owner")
    saved = admin.call("PUT", "/me/preferences/organization", {"ui": "classic"})
    assert saved.status_code == 200
    body = saved.json()
    assert body["can_set_defaults"] is True
    assert body["preferences"][0]["organization_default"] == "classic"
    assert body["preferences"][0]["effective"] == "classic"


def test_the_routes_need_a_sign_in() -> None:
    app = create_app(
        Settings(env="local", auth_dev_bypass=False, entra_tenant_id="", entra_audience="")
    )
    assert TestClient(app).get("/api/v1/me/preferences").status_code == 401
