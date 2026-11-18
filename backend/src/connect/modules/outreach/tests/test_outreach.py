"""Sam's rules: hiring, settings, leads, the CSV import, and the email."""

from dataclasses import replace

import pytest

from connect.modules.outreach.domain.agent import Settings, clean_settings
from connect.modules.outreach.domain.checklist import build_checklist
from connect.modules.outreach.domain.lead import (
    MAX_IMPORT_ROWS,
    clean_email,
    clean_lead,
    parse_csv,
)
from connect.modules.outreach.domain.template import clean_template
from connect.modules.outreach.tests.fakes import MEMBER, OTHER, OWNER, TENANT, World
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)

ADA = clean_lead(email="Ada@Example.com", first_name="Ada", last_name="Lovelace", company="Acme")


def _settings(**changes: object) -> Settings:
    values: dict[str, object] = {
        "agent_name": "Sam",
        "business_name": "Example Supply Co",
        "from_name": "Pat Example",
        "reply_to": "pat@example.com",
        "mailing_address": "1 Main St\nLaurel, MD 20707",
        "time_zone": "America/New_York",
        "mode": "manual",
        "test_mode": True,
        "test_address": "tests@example.com",
        "follow_up_gap_days": 3,
        "max_touches": 5,
        "daily_cap": 25,
        "window_start": "08:00",
        "window_end": "17:00",
    }
    values.update(changes)
    return clean_settings(**values)  # type: ignore[arg-type]


# Hiring and settings


async def test_nothing_exists_until_sam_is_hired() -> None:
    overview = await World().desk.overview(TENANT)
    assert overview.agent is None
    assert overview.checklist is None


async def test_hiring_starts_in_manual_and_test_mode() -> None:
    world = World()
    agent = await world.desk.hire(OWNER, TENANT, business_name="  Example   Supply Co ")
    assert agent.settings.business_name == "Example Supply Co"
    assert agent.settings.mode == "manual"
    assert agent.settings.test_mode is True
    assert agent.settings.daily_cap == 25


async def test_hiring_twice_keeps_the_first_settings() -> None:
    world = World()
    desk = await world.hired()
    await desk.update_settings(OWNER, TENANT, _settings(daily_cap=10))
    again = await desk.hire(OWNER, TENANT, business_name="Another Name")
    assert again.settings.daily_cap == 10
    assert again.settings.business_name == "Example Supply Co"


async def test_only_an_administrator_hires_or_changes_settings() -> None:
    world = World()
    with pytest.raises(PermissionDeniedError):
        await world.desk.hire(MEMBER, TENANT, business_name="")
    desk = await world.hired()
    with pytest.raises(PermissionDeniedError):
        await desk.update_settings(MEMBER, TENANT, _settings())


async def test_test_mode_needs_an_address_to_send_tests_to() -> None:
    desk = await World().hired()
    with pytest.raises(ValidationError, match="test emails"):
        await desk.update_settings(OWNER, TENANT, _settings(test_address=""))
    saved = await desk.update_settings(OWNER, TENANT, _settings(test_mode=False, test_address=""))
    assert saved.settings.test_mode is False


@pytest.mark.parametrize(
    "changes",
    [
        {"agent_name": " "},
        {"time_zone": "Mars/Olympus"},
        {"mode": "always"},
        {"reply_to": "not-an-address"},
        {"daily_cap": 0},
        {"daily_cap": 201},
        {"max_touches": 11},
        {"follow_up_gap_days": 0},
        {"window_start": "8am"},
        {"window_start": "17:00", "window_end": "08:00"},
        {"mailing_address": "x" * 301},
    ],
)
def test_settings_reject_values_outside_the_limits(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        _settings(**changes)


def test_the_from_name_falls_back_to_the_agent_name() -> None:
    assert _settings(from_name="").sender_name == "Sam"
    assert _settings().sender_name == "Pat Example"


# The checklist


def test_checklist_follows_the_data_and_is_ready_only_when_every_step_is_done() -> None:
    empty = build_checklist(
        settings=Settings(), active_leads=0, template_saved=False, mailbox_connected=False
    )
    assert [item.state for item in empty.items] == ["todo", "todo", "todo", "todo"]
    almost = build_checklist(
        settings=_settings(), active_leads=3, template_saved=True, mailbox_connected=False
    )
    assert [item.state for item in almost.items] == ["done", "done", "done", "todo"]
    assert (almost.done, almost.ready) == (3, False)
    full = build_checklist(
        settings=_settings(), active_leads=3, template_saved=True, mailbox_connected=True
    )
    assert (full.done, full.ready) == (4, True)


def test_business_step_needs_both_the_name_and_the_mailing_address() -> None:
    no_address = replace(_settings(), mailing_address="")
    checklist = build_checklist(
        settings=no_address, active_leads=1, template_saved=True, mailbox_connected=True
    )
    assert checklist.items[0].state == "todo"


# Leads


async def test_leads_cannot_be_added_before_sam_is_hired() -> None:
    with pytest.raises(ConflictError, match="hire Sam first"):
        await World().desk.add_lead(TENANT, ADA)


async def test_a_lead_is_stored_with_a_lowercase_address() -> None:
    desk = await World().hired()
    lead = await desk.add_lead(TENANT, ADA)
    assert lead.email == "ada@example.com"
    assert lead.status == "active"
    assert lead.source == "manual"


async def test_the_same_address_cannot_be_added_twice() -> None:
    desk = await World().hired()
    await desk.add_lead(TENANT, ADA)
    with pytest.raises(ConflictError, match="already in your list"):
        await desk.add_lead(
            TENANT, clean_lead(email="ADA@example.com", first_name="", last_name="", company="")
        )


async def test_do_not_contact_survives_adding_the_address_again() -> None:
    desk = await World().hired()
    lead = await desk.add_lead(TENANT, ADA)
    stopped = await desk.set_do_not_contact(TENANT, lead.id, stop=True)
    assert stopped.status == "do_not_contact"
    with pytest.raises(ConflictError, match="do not contact"):
        await desk.add_lead(TENANT, ADA)
    result = await desk.import_leads(TENANT, "email\nada@example.com\n")
    assert (result.added, result.suppressed) == (0, 1)
    assert (await desk.set_do_not_contact(TENANT, lead.id, stop=False)).status == "active"


async def test_an_unsubscribed_or_bounced_lead_cannot_be_switched_back_on() -> None:
    world = World()
    desk = await world.hired()
    lead = await desk.add_lead(TENANT, ADA)
    for status in ("unsubscribed", "bounced"):
        world.leads.rows[lead.id] = replace(lead, status=status)
        with pytest.raises(ConflictError):
            await desk.set_do_not_contact(TENANT, lead.id, stop=False)


async def test_one_tenant_cannot_reach_another_tenants_lead() -> None:
    world = World()
    desk = await world.hired()
    lead = await desk.add_lead(TENANT, ADA)
    await desk.hire(OWNER, OTHER, business_name="Other Co")
    with pytest.raises(NotFoundError):
        await desk.set_do_not_contact(OTHER, lead.id, stop=True)
    assert (await desk.leads(OTHER, query="", status=None, limit=25, offset=0)).total == 0


async def test_leads_are_searched_and_filtered_by_status() -> None:
    desk = await World().hired()
    ada = await desk.add_lead(TENANT, ADA)
    await desk.add_lead(
        TENANT, clean_lead(email="bo@other.test", first_name="Bo", last_name="", company="Zed")
    )
    await desk.set_do_not_contact(TENANT, ada.id, stop=True)
    assert (await desk.leads(TENANT, query="zed", status=None, limit=25, offset=0)).total == 1
    assert (
        await desk.leads(TENANT, query="", status="do_not_contact", limit=25, offset=0)
    ).total == 1
    overview = await desk.overview(TENANT)
    assert (overview.active_leads, overview.stopped_leads) == (1, 1)
    with pytest.raises(ValidationError):
        await desk.leads(TENANT, query="", status="sleeping", limit=25, offset=0)


# The CSV import


async def test_import_counts_what_it_added_and_what_it_skipped() -> None:
    desk = await World().hired()
    await desk.add_lead(TENANT, ADA)
    text = (
        "First Name,Last Name,Email Address,Company,Notes\n"
        "Ada,Lovelace,ada@example.com,Acme,already here\n"
        "Bo,Diddley,BO@example.com,Zed,new\n"
        "Bo,Again,bo@example.com,Zed,repeat in file\n"
        ",,not-an-address,,bad\n"
        "\n"
        "Cy,Young,cy@example.com,,new\n"
    )
    result = await desk.import_leads(TENANT, text)
    assert (result.added, result.duplicates, result.repeated) == (2, 1, 1)
    assert result.invalid_total == 1
    assert result.invalid[0].line == 5
    page = await desk.leads(TENANT, query="", status=None, limit=25, offset=0)
    assert page.total == 3
    imported = next(lead for lead in page.items if lead.email == "bo@example.com")
    assert (imported.first_name, imported.company, imported.source) == ("Bo", "Zed", "import")


def test_import_reads_a_single_name_column_and_ignores_a_byte_order_mark() -> None:
    parsed = parse_csv("﻿Name,E-mail\nGrace Brewster Hopper,grace@example.com\n")
    assert parsed.rows[0].first_name == "Grace"
    assert parsed.rows[0].last_name == "Brewster Hopper"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "empty"),
        ("\n\n", "empty"),
        ("name,company\nAda,Acme\n", "Email"),
        ("email\n" + "a@example.com\n" * (MAX_IMPORT_ROWS + 1), "at most"),
    ],
)
def test_import_refuses_a_file_it_cannot_use(text: str, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        parse_csv(text)


@pytest.mark.parametrize("value", ["", "plain", "a@b", "a b@example.com", "a@example..com"])
def test_bad_addresses_are_rejected(value: str) -> None:
    with pytest.raises(ValidationError):
        clean_email(value)


# The email


async def test_email_is_saved_and_previewed_for_a_lead() -> None:
    desk = await World().hired()
    await desk.update_settings(OWNER, TENANT, _settings())
    lead = await desk.add_lead(TENANT, ADA)
    template = clean_template(
        subject="Quick question for {{company}}",
        body="Hi {{ firstName }},\r\n\r\nI'm {{senderName}} from {{businessName}}.",
    )
    await desk.save_template(MEMBER, TENANT, template)
    preview = await desk.preview(TENANT, lead_id=lead.id)
    assert preview.subject == "Quick question for Acme"
    assert preview.body == "Hi Ada,\n\nI'm Pat Example from Example Supply Co."
    assert preview.missing == ()
    assert (await desk.overview(TENANT)).template_saved is True


async def test_preview_names_the_fields_a_lead_has_no_value_for() -> None:
    desk = await World().hired()
    await desk.add_lead(
        TENANT, clean_lead(email="x@example.com", first_name="", last_name="", company="")
    )
    await desk.save_template(
        OWNER, TENANT, clean_template(subject="Hi {{firstName}}", body="About {{company}}.")
    )
    preview = await desk.preview(TENANT, lead_id=None)
    assert preview.subject == "Hi "
    assert preview.missing == ("firstName", "company")


async def test_preview_needs_a_saved_email_and_a_lead() -> None:
    desk = await World().hired()
    with pytest.raises(NotFoundError, match="save the email"):
        await desk.preview(TENANT, lead_id=None)
    await desk.save_template(OWNER, TENANT, clean_template(subject="Hello", body="Hi."))
    with pytest.raises(NotFoundError, match="add a lead"):
        await desk.preview(TENANT, lead_id=None)


@pytest.mark.parametrize(
    ("subject", "body", "message"),
    [
        ("", "Hi", "subject"),
        ("Hello", "  ", "write the email"),
        ("x" * 151, "Hi", "subject is too long"),
        ("Hello", "x" * 4001, "4000 characters"),
        ("Hello", "word " * 501, "500 words"),
        ("Hello {{nickname}}", "Hi {{firstName}} {{ ssn }}", "nickname"),
    ],
)
def test_email_limits(subject: str, body: str, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        clean_template(subject=subject, body=body)
