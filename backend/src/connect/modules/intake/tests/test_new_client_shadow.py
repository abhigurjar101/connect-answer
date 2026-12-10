"""A new client starts in Shadow: nothing is sent outside until a person at the client turns
sending on. A client that saved its settings keeps exactly what it saved."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast

from connect.modules.intake.api.routes import IntakeSettingsModel
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.domain.workflow import TEAM, Settings
from connect.modules.intake.infrastructure.repository import settings_from_json, settings_json
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World, all_at


def test_every_team_member_starts_in_shadow() -> None:
    settings = Settings()
    assert {settings.level(member.key) for member in TEAM} == {"shadow"}
    # The highest level a process may set is unchanged.
    assert settings.process_ceiling == "suggest"


def test_saved_settings_keep_what_was_saved() -> None:
    saved = settings_json(Settings(autonomy=all_at("suggest", intake="automatic")))
    back = settings_from_json(saved)
    assert back.level("document_chaser") == "suggest"
    assert back.level("intake") == "automatic"
    # Settings saved before a team member existed keep the level clients started at then.
    older = {**saved, "autonomy": {"intake": "automatic"}}
    assert settings_from_json(older).level("document_chaser") == "suggest"


def test_the_settings_screen_is_sent_a_level_for_every_team_member() -> None:
    for settings in (
        Settings(),
        settings_from_json({"autonomy": {"intake": "automatic"}}),
        settings_from_json({}),
    ):
        sent = IntakeSettingsModel.of(
            cast(
                Any,
                SimpleNamespace(
                    settings=settings, branch=SimpleNamespace(name="", npi="", tax_id="")
                ),
            )
        )
        assert set(sent.autonomy) == {member.key for member in TEAM}


async def _new_client() -> World:
    world = World()
    del world.store.agents[TENANT]
    agent = await world.desk.hire(TENANT, Actor(USER, administrator=True))
    assert {agent.settings.level(member.key) for member in TEAM} == {"shadow"}
    return world


async def test_a_new_client_sends_nothing_until_a_person_turns_sending_on() -> None:
    world = await _new_client()
    chasing = await world.one(CPAP_FAX.split("\f")[0])
    assert chasing.shadow and chasing.state == "done"
    assert world.outbox.sent == {}

    # A person at the client turns sending on for the Document Chaser on the settings screen.
    world = await _new_client()
    stored = world.store.agents[TENANT]
    world.store.agents[TENANT] = replace(
        stored,
        settings=replace(
            stored.settings,
            autonomy={**stored.settings.autonomy, "document_chaser": "suggest"},
        ),
    )
    asked = await world.one(CPAP_FAX.split("\f")[0])
    assert (asked.stage, asked.waiting_for) == ("documents", "doctor"), asked.detail
    assert len(world.outbox.all("fax")) == 1
