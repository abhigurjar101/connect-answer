"""Message wording with merge fields, text segments and the contact hours."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from connect.modules.intake.domain.contact_hours import check_hours, inside, next_open
from connect.modules.intake.domain.messages import doctor_request, patient_message
from connect.modules.intake.domain.templates import (
    BUILT_IN,
    CHANNELS,
    MESSAGE_KINDS,
    PATIENT_FIELDS,
    clean_template,
    render,
)
from connect.modules.intake.domain.workflow import Settings, clean_settings
from connect.modules.messaging.domain.templates import fields_in, segments
from connect.platform.common.errors import ValidationError

# ---- rendering --------------------------------------------------------------------------


def test_fields_are_filled_and_an_empty_value_takes_its_fallback_words() -> None:
    body = render(
        "order_received",
        "Hi {first_name}, {client_name} has your order. Call {client_phone}. Reply STOP.",
        {"first_name": "Sam", "client_name": "", "client_phone": "5550100100"},
    )
    assert body == (
        "Hi Sam, Your medical equipment provider has your order. Call 5550100100. Reply STOP."
    )


def test_a_field_not_allowed_for_the_message_is_never_filled() -> None:
    body = render(
        "follow_up", "{first_name} {patient_dob} {missing_items}", {"patient_dob": "1957"}
    )
    assert body == "there  "


def test_the_built_in_wording_is_used_when_the_client_has_none() -> None:
    body = patient_message(
        "registration_link",
        "",
        practice="Sample Medical Supply",
        callback_phone="",
        link="https://app.example.test/p/x",
    )
    assert body.startswith("Sample Medical Supply: please confirm your details")
    assert "https://app.example.test/p/x" in body and "Reply STOP" in body
    again = patient_message(
        "registration_link", "", practice="S", callback_phone="", link="L", reminder=1
    )
    assert again.startswith("Reminder: ")


def test_every_built_in_wording_uses_only_its_own_fields() -> None:
    for kind in MESSAGE_KINDS:
        for channel in CHANNELS[kind]:
            assert clean_template(kind, channel, BUILT_IN[kind]) == BUILT_IN[kind].strip()


def test_the_doctor_request_names_the_patient_by_initials_and_carries_the_reference() -> None:
    request = doctor_request(
        practice="Sample Medical Supply",
        callback_phone="",
        order_number="ORD-000001",
        physician_name="",
        patient_initials="T.S.",
        patient_dob="1957-03-04",
        missing=("The sleep study", "AHI"),
        prefilled=(("HCPCS", "E0601"),),
        reminder=2,
        final=True,
        reference="OS-7K3M-9QX2",
    )
    assert request.subject.startswith("FINAL REMINDER: ")
    assert "  1. The sleep study\n  2. AHI" in request.body
    assert "OS-7K3M-9QX2" in request.body and "To the ordering physician:" in request.body
    custom = doctor_request(
        practice="S",
        callback_phone="",
        order_number="ORD-1",
        physician_name="Dr. Who",
        patient_initials="T.S.",
        patient_dob="",
        missing=("AHI",),
        prefilled=(),
        template="Dear {doctor_name}, order {order_number} needs:\n{missing_items}",
    )
    assert custom.body == "Dear Dr. Who, order ORD-1 needs:\n  1. AHI"


# ---- refusing wording ---------------------------------------------------------------------


def test_an_unknown_field_is_refused_in_plain_words() -> None:
    with pytest.raises(ValidationError, match=r"\{diagnosis\} is not a merge field"):
        clean_template("order_received", "text", "Your {diagnosis} order. Reply STOP")


def test_a_patient_message_cannot_use_a_field_that_is_not_patient_safe() -> None:
    with pytest.raises(ValidationError, match="cannot go in a message to a patient"):
        clean_template("follow_up", "email", "About {patient_initials} and {order_number}")
    with pytest.raises(ValidationError, match="cannot go in a request to a doctor"):
        clean_template("doctor_request", "fax", "Dear {doctor_name}, {first_name}")
    assert set(fields_in("{ first_name } {link}")) <= set(PATIENT_FIELDS)


def test_other_wording_problems_are_refused() -> None:
    with pytest.raises(ValidationError, match="Reply STOP"):
        clean_template("order_received", "text", "{client_name}: we have your order.")
    # An email does not need the STOP words.
    assert clean_template("order_received", "email", "{client_name}: we have it.") != ""
    with pytest.raises(ValidationError, match="both braces"):
        clean_template("order_received", "email", "Hi {first_name")
    with pytest.raises(ValidationError, match="not sent by fax"):
        clean_template("order_received", "fax", "Hi")
    with pytest.raises(ValidationError, match="under 1600"):
        clean_template("order_received", "email", "x" * 1601)
    assert clean_template("order_received", "text", "  ") == ""


# ---- segments -----------------------------------------------------------------------------


def test_plain_text_fits_160_characters_in_one_message_then_153_each() -> None:
    assert segments("").segments == 0
    assert segments("a" * 160).segments == 1
    assert segments("a" * 161).segments == 2
    assert segments("a" * 306).segments == 2
    assert segments("a" * 307).segments == 3
    assert not segments("a" * 161).unicode


def test_some_plain_characters_count_twice() -> None:
    assert segments("[" * 80).segments == 1
    assert segments("[" * 81).segments == 2


def test_any_other_character_makes_the_messages_shorter() -> None:
    text = "Thanks ✓" + "a" * 62
    assert len(text) == 70 and segments(text).segments == 1 and segments(text).unicode
    assert segments(text + "a").segments == 2
    assert segments("a" * 134 + "✓").segments == 3


# ---- contact hours ------------------------------------------------------------------------

EASTERN = "America/New_York"


def test_a_message_inside_the_hours_goes_now() -> None:
    noon = datetime(2026, 11, 24, 17, 0, tzinfo=UTC)  # 12:00 in New York
    assert next_open(noon, "08:00", "20:00", EASTERN) is None
    assert inside(noon, "08:00", "20:00", EASTERN)


def test_before_the_hours_it_waits_for_the_start_the_same_day() -> None:
    early = datetime(2026, 11, 24, 11, 0, tzinfo=UTC)  # 06:00 in New York
    assert next_open(early, "08:00", "20:00", EASTERN) == datetime(2026, 11, 24, 13, 0, tzinfo=UTC)


def test_after_the_hours_it_waits_for_the_next_morning() -> None:
    late = datetime(2026, 11, 25, 1, 0, tzinfo=UTC)  # 20:00 in New York, the 24th
    assert next_open(late, "08:00", "20:00", EASTERN) == datetime(2026, 11, 25, 13, 0, tzinfo=UTC)
    just_before = datetime(2026, 11, 25, 0, 59, tzinfo=UTC)  # 19:59
    assert next_open(just_before, "08:00", "20:00", EASTERN) is None


def test_the_hours_follow_the_clients_time_zone_and_summer_time() -> None:
    summer = datetime(2026, 7, 1, 12, 30, tzinfo=UTC)  # 08:30 in New York in summer
    assert inside(summer, "08:00", "20:00", EASTERN)
    assert not inside(summer, "08:00", "20:00", "America/Los_Angeles")  # 05:30


def test_hours_that_cannot_work_are_refused() -> None:
    with pytest.raises(ValidationError, match="start before they end"):
        check_hours("20:00", "08:00", EASTERN)
    with pytest.raises(ValidationError, match="HH:MM"):
        check_hours("8am", "20:00", EASTERN)
    with pytest.raises(ValidationError, match="time zone"):
        check_hours("08:00", "20:00", "Mars/Olympus")
    with pytest.raises(ValidationError, match="10 digits"):
        clean_settings(Settings(return_fax="555"))
    assert clean_settings(Settings(return_fax="(555) 010-0101")).return_fax
