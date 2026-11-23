# pyright: reportPrivateUsage=false
"""Signature, booking link, blanks with a fallback, several emails, and groups."""

from dataclasses import replace
from uuid import uuid4

import pytest

from connect.modules.outreach.domain.agent import Settings, clean_settings
from connect.modules.outreach.domain.lead import Lead, clean_lead
from connect.modules.outreach.domain.template import clean_template, render
from connect.modules.outreach.tests.fakes import NOW, OWNER, TENANT, World
from connect.modules.outreach.tests.test_sending import _ready, _settings
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError


def _lead(**changes: object) -> Lead:
    lead = Lead(
        id=uuid4(),
        tenant_id=TENANT,
        email="lee@acme.test",
        first_name="Lee",
        last_name="Park",
        company="Acme",
        status="active",
        source="manual",
        created_at=NOW,
        title="Practice manager",
    )
    return replace(lead, **changes)  # type: ignore[arg-type]


# Blanks, signature and booking link


def test_a_blank_with_a_fallback_never_stops_a_send() -> None:
    template = clean_template(subject="Hi {{firstName|there}}", body="Hello {{firstName|there}}.")
    preview = render(template, lead=_lead(first_name=""), settings=Settings())
    assert (preview.subject, preview.missing) == ("Hi there", ())
    assert render(template, lead=_lead(), settings=Settings()).subject == "Hi Lee"


def test_a_blank_without_a_fallback_is_still_missing() -> None:
    preview = render(
        clean_template(subject="Hi", body="As {{title}} at {{company}}"),
        lead=_lead(title=""),
        settings=Settings(),
    )
    assert preview.missing == ("title",)


def test_unknown_blanks_and_long_fallbacks_are_refused() -> None:
    with pytest.raises(ValidationError, match="unknown"):
        clean_template(subject="Hi", body="{{nickname|friend}}")
    with pytest.raises(ValidationError, match="at most 40"):
        clean_template(subject="Hi", body="{{firstName|" + "x" * 41 + "}}")


def test_the_signature_and_booking_line_are_added() -> None:
    settings = replace(
        Settings(), signature="Pat Example\nExample Supply Co", booking_url="https://cal.test/pat"
    )
    preview = render(clean_template(subject="Hi", body="Hello."), lead=_lead(), settings=settings)
    assert preview.body == (
        "Hello.\n\nPick a time that suits you: https://cal.test/pat\n\n"
        "Pat Example\nExample Supply Co"
    )


def test_the_booking_line_is_not_added_twice() -> None:
    settings = replace(Settings(), booking_url="https://cal.test/pat")
    body = render(
        clean_template(subject="Hi", body="Book here: {{bookingLink}}"),
        lead=_lead(),
        settings=settings,
    ).body
    assert body.count("https://cal.test/pat") == 1
    off = replace(settings, append_booking=False)
    assert (
        "cal.test"
        not in render(clean_template(subject="Hi", body="Hello."), lead=_lead(), settings=off).body
    )


def test_a_missing_booking_link_counts_as_missing() -> None:
    preview = render(
        clean_template(subject="Hi", body="Book: {{bookingLink}}"),
        lead=_lead(),
        settings=Settings(),
    )
    assert preview.missing == ("bookingLink",)


def test_settings_check_links_alert_addresses_and_hot_rules() -> None:
    good = _settings(
        booking_url="https://cal.test/pat",
        notify_emails=["a@example.com, b@example.com", "A@example.com"],
        hot_on=["interested", "any_reply"],
    )
    assert good.notify_emails == ("a@example.com", "b@example.com")
    assert good.hot_on == ("interested", "any_reply")
    with pytest.raises(ValidationError, match="booking link"):
        _settings(booking_url="javascript:alert(1)")
    with pytest.raises(ValidationError, match="hot"):
        _settings(hot_on=["everything"])
    with pytest.raises(ValidationError, match="at most 5"):
        _settings(report_emails=[f"r{n}@example.com" for n in range(6)])
    assert clean_settings is not None


# Several emails


async def test_up_to_ten_emails_and_the_first_is_the_default() -> None:
    world = World()
    await world.hired()
    first = await world.desk.add_template(
        TENANT, name="Intro", template=clean_template(subject="A", body="Body A")
    )
    assert first.is_default
    for number in range(9):
        await world.desk.add_template(
            TENANT, name=f"Email {number}", template=clean_template(subject="B", body="Body B")
        )
    with pytest.raises(ConflictError, match="at most 10"):
        await world.desk.add_template(
            TENANT, name="Too many", template=clean_template(subject="C", body="C")
        )
    with pytest.raises(ConflictError, match="name"):
        await world.desk.update_template(
            TENANT,
            (await world.desk.templates(TENANT))[1].id,
            name="intro",
            template=clean_template(subject="B", body="B"),
        )


async def test_the_default_cannot_be_removed_until_another_is_default() -> None:
    world = World()
    await world.hired()
    first = await world.desk.add_template(
        TENANT, name="One", template=clean_template(subject="A", body="A")
    )
    second = await world.desk.add_template(
        TENANT, name="Two", template=clean_template(subject="B", body="B")
    )
    with pytest.raises(ConflictError, match="default"):
        await world.desk.delete_template(TENANT, first.id)
    await world.desk.make_default(TENANT, second.id)
    await world.desk.delete_template(TENANT, first.id)
    assert [item.name for item in await world.desk.templates(TENANT)] == ["Two"]
    assert await world.templates.get(TENANT) is not None


# Groups and who gets which email


async def _world_with_groups() -> tuple[World, dict[str, object]]:
    world = World()
    await _ready(world, leads=4)
    desk = world.desk
    other = await desk.add_template(
        TENANT,
        name="Dentists",
        template=clean_template(
            subject="Dentists, {{firstName}}", body="Hi dentist {{firstName}}."
        ),
    )
    group = await desk.add_group(TENANT, name="Dentists", template_id=other.id)
    leads = sorted(world.leads.rows.values(), key=lambda item: item.email)
    await desk.change_members(TENANT, group.id, [leads[0].id, leads[1].id], add=True)
    return world, {"template": other, "group": group, "leads": leads}


async def test_a_group_with_an_email_sends_that_email_to_its_members() -> None:
    world, made = await _world_with_groups()
    await world.sender.run(TENANT, administrator=True)
    subjects = sorted(item.subject for item in world.sends.rows.values())
    assert subjects == [
        "Dentists, Lead0",
        "Dentists, Lead1",
        "Quick question, Lead2",
        "Quick question, Lead3",
    ]
    template = made["template"]
    assert {item.template_id for item in world.sends.rows.values()} >= {template.id}  # type: ignore[attr-defined]


async def test_sending_to_one_group_reaches_only_that_group() -> None:
    world, made = await _world_with_groups()
    group = made["group"]
    result = await world.sender.run(TENANT, administrator=True, group_id=group.id)  # type: ignore[attr-defined]
    assert result.sent == 2
    assert (await world.sender.overview(TENANT)).waiting == 2


async def test_sending_one_email_to_chosen_leads() -> None:
    world, made = await _world_with_groups()
    leads = made["leads"]
    default = (await world.desk.templates(TENANT))[0]
    result = await world.sender.run(
        TENANT,
        administrator=True,
        lead_ids=[leads[0].id, leads[3].id],  # type: ignore[index]
        template_id=default.id,
    )
    assert result.sent == 2
    assert all(item.subject.startswith("Quick question") for item in world.sends.rows.values())


async def test_a_lead_of_its_own_email_beats_its_group() -> None:
    world, made = await _world_with_groups()
    leads = made["leads"]
    third = await world.desk.add_template(
        TENANT, name="VIP", template=clean_template(subject="VIP {{firstName}}", body="Hello VIP.")
    )
    lead = leads[0]  # type: ignore[index]
    world.leads.rows[lead.id] = replace(world.leads.rows[lead.id], template_id=third.id)
    await world.sender.run(TENANT, administrator=True, lead_ids=[lead.id])
    assert [item.subject for item in world.sends.rows.values()] == ["VIP Lead0"]


async def test_a_deleted_email_falls_back_to_the_default() -> None:
    world, made = await _world_with_groups()
    template = made["template"]
    await world.desk.delete_template(TENANT, template.id)  # type: ignore[attr-defined]
    await world.sender.run(TENANT, administrator=True)
    assert all(item.subject.startswith("Quick question") for item in world.sends.rows.values())


async def test_unknown_groups_and_emails_are_refused() -> None:
    world, _ = await _world_with_groups()
    with pytest.raises(NotFoundError):
        await world.sender.run(TENANT, administrator=True, group_id=uuid4())
    with pytest.raises(NotFoundError):
        await world.sender.run(TENANT, administrator=True, template_id=uuid4())
    with pytest.raises(NotFoundError):
        await world.desk.add_group(TENANT, name="X", template_id=uuid4())


async def test_group_names_are_unique_and_removing_a_group_keeps_its_leads() -> None:
    world, made = await _world_with_groups()
    with pytest.raises(ConflictError):
        await world.desk.add_group(TENANT, name="dentists", template_id=None)
    group = made["group"]
    await world.desk.delete_group(TENANT, group.id)  # type: ignore[attr-defined]
    assert len(world.leads.rows) == 4
    assert await world.desk.groups(TENANT) == []


async def test_members_can_be_added_once_and_removed() -> None:
    world, made = await _world_with_groups()
    leads = made["leads"]
    group = made["group"]
    ids = [lead.id for lead in leads]  # type: ignore[attr-defined]
    assert await world.desk.change_members(TENANT, group.id, ids, add=True) == 2  # type: ignore[attr-defined]
    assert await world.desk.change_members(TENANT, group.id, ids[:1], add=False) == 1  # type: ignore[attr-defined]
    assert (await world.desk.groups(TENANT))[0].size == 3


async def test_a_test_send_can_use_any_saved_email() -> None:
    world, made = await _world_with_groups()
    template = made["template"]
    await world.sender.send_test(TENANT, template_id=template.id)  # type: ignore[attr-defined]
    assert b"Dentists" in world.google.sent[-1]
    assert clean_lead is not None and OWNER is not None
