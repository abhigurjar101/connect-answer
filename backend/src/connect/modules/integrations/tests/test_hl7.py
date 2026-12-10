"""HL7 version 2 with no database and no network: reading and writing the encoding, the
escapes, acknowledgements, what an ADT, SIU and ORU message says, the messages written
from the client's records, an HL7 connection's settings.
All names and numbers are invented.

Parity list (from the existing product's HL7 feeds, as tests):

- ADT A04, A08, A28, A31 name a person; SIU S12 to S15 a booking; ORU R01 results.
- ADT, SIU, ORU and DFT are written for a partner, each with MSH and the person's PID.
- Every message is acknowledged (AA, AE, AR) with the control id it answers.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from connect.modules.integrations.domain.hl7 import (
    Encoding,
    Hl7Problem,
    Party,
    acknowledge,
    escape,
    parse,
    read_ack,
    read_date,
    read_timestamp,
    refuse_unreadable,
    timestamp,
    unescape,
)
from connect.modules.integrations.domain.hl7_records import (
    AppointmentOut,
    ChargeOut,
    ChargesOut,
    Observation,
    PersonOut,
    ResultFacts,
    adt_message,
    dft_message,
    kind_of,
    oru_message,
    read_appointment,
    read_person,
    read_results,
    siu_message,
    taken,
)
from connect.modules.integrations.domain.results import clean_result, hl7_settings
from connect.platform.common.errors import ValidationError

AT = datetime(2026, 12, 3, 9, 30, tzinfo=UTC)

ADT = (
    "MSH|^~\\&|FIXTUREEHR|FIXTURE HOSP|CONNECT|CLIENT|20261203093000-0600||ADT^A04^ADT_A01|"
    "MSG0001|P|2.5.1\r"
    "EVN|A04|20261203093000\r"
    "PID|1||900100^^^FIXTURE^MR~55^^^OTHER^PI||Fixture^Riley^Q||19610203|F|||"
    "12 Sample St^Apt 2^Testville^TX^75001||(555)010-0001^PRN^PH~^NET^Internet^riley@example.test"
    "~5550100002^PRN^CP\r"
    "PV1|1|O\r"
)


def test_a_message_is_read_by_position() -> None:
    message = parse(ADT)
    assert message.message_type == "ADT" and message.trigger == "A04"
    assert message.control_id == "MSG0001" and message.version == "2.5.1"
    assert message.get("PID-5-1") == "Fixture" and message.get("PID-5-2") == "Riley"
    assert message.get("MSH-4") == "FIXTURE HOSP"
    pid = message.first("PID")
    assert pid is not None and pid.repetitions(3) == 2
    assert pid.value(3, 1, rep=2) == "55"
    assert message.sent_at == datetime(2026, 12, 3, 15, 30, tzinfo=UTC)
    assert kind_of(message) == "hl7.adt.a04" and taken(message)


def test_line_feeds_and_blank_lines_are_read() -> None:
    message = parse(ADT.replace("\r", "\r\n") + "\r\n\r\n")
    assert len(message.segments) == 4


def test_what_is_not_a_message_is_refused() -> None:
    with pytest.raises(Hl7Problem):
        parse("PID|1||x")
    with pytest.raises(Hl7Problem):
        parse("MSH|^~\\&|A\rpid|1")
    with pytest.raises(Hl7Problem):
        parse("MSH|^^\\&|A")


def test_escapes_round_trip() -> None:
    encoding = Encoding()
    text = "A|B^C~D\\E&F\nG"
    escaped = escape(text, encoding)
    assert "|" not in escaped and "^" not in escaped and "\n" not in escaped
    assert unescape(escaped, encoding) == text
    assert unescape("\\X41\\B", encoding) == "AB"
    assert unescape("\\Z99\\", encoding) == "\\Z99\\"


def test_written_text_is_escaped_and_read_back() -> None:
    person = PersonOut(
        "c-1",
        {"first_name": "Ann^Marie", "last_name": "O|Fixture", "dob": "1970-05-06", "gender": "F"},
    )
    text = adt_message(Party(), event="A08", control_id="C1", at=AT, person=person)
    message = parse(text)
    assert message.get("PID-5-1") == "O|Fixture" and message.get("PID-5-2") == "Ann^Marie"
    assert message.get("PID-7") == "19700506"
    assert message.encode() == text


def test_times_and_dates() -> None:
    assert read_timestamp("20261203") == datetime(2026, 12, 3, tzinfo=UTC)
    assert read_timestamp("202612030930+0100") == datetime(2026, 12, 3, 8, 30, tzinfo=UTC)
    zone = timezone(timedelta(hours=-6))
    assert read_timestamp("20261203093000", zone) == datetime(2026, 12, 3, 15, 30, tzinfo=UTC)
    assert read_timestamp("not a time") is None and read_timestamp("20261340") is None
    assert read_date("19610203") == "1961-02-03" and read_date("1961") == ""
    assert timestamp(AT) == "20261203093000+0000"


def test_acknowledgements() -> None:
    message = parse(ADT)
    answer = acknowledge(message, "AA", control_id="ACK1", at=AT)
    ack = read_ack(answer)
    assert ack.accepted and ack.control_id == "MSG0001"
    reply = parse(answer)
    assert reply.get("MSH-3") == "CONNECT" and reply.get("MSH-5") == "FIXTUREEHR"
    refused = read_ack(acknowledge(message, "AR", control_id="ACK2", at=AT, text="no"))
    assert refused.refused and refused.text == "no"
    unreadable = read_ack(
        refuse_unreadable("MSH|^~\\&|A|B|C|D|T||ADT^A04|X9|P", control_id="Z", at=AT, text="bad")
    )
    assert unreadable.code == "AR" and unreadable.control_id == "X9"
    with pytest.raises(Hl7Problem):
        read_ack("MSH|^~\\&|A|B|C|D|T||ACK|1|P|2.5.1\r")


def test_a_person_is_read_from_pid() -> None:
    values = read_person(parse(ADT))
    assert values == {
        "external_id": "900100",
        "last_name": "Fixture",
        "first_name": "Riley",
        "middle_name": "Q",
        "dob": "1961-02-03",
        "gender": "F",
        "address": "12 Sample St",
        "address2": "Apt 2",
        "city": "Testville",
        "state": "TX",
        "zip": "75001",
        "phone": "(555)010-0001",
        "email": "riley@example.test",
        "mobile": "5550100002",
    }


def test_an_appointment_is_read_from_siu() -> None:
    text = (
        "MSH|^~\\&|EHR|H|CONNECT|C|20261203||SIU^S12^SIU_S12|M2|P|2.5.1\r"
        "SCH|P-7^EHR|F-9^EHR|||||^Mask fitting|^Fitting|30|MIN|^^^20261210140000\r"
        "PID|1||900100^^^H^MR||Fixture^Riley||19610203\r"
        "RGS|1\r"
        "AIP|1||DR1^Doc^Fixture|||20261210140000\r"
    )
    facts = read_appointment(parse(text), timezone(timedelta(hours=-6)))
    assert facts.event == "S12" and facts.external_id == "F-9"
    assert facts.starts_at == datetime(2026, 12, 10, 20, 0, tzinfo=UTC)
    assert facts.minutes == 30 and facts.reason == "Mask fitting" and facts.kind == "Fitting"
    assert facts.resources == ("AIP:DR1",)


def test_results_are_read_from_oru() -> None:
    text = (
        "MSH|^~\\&|LAB|L|CONNECT|C|20261203||ORU^R01^ORU_R01|M3|P|2.5.1\r"
        "PID|1||900100^^^H^MR||Fixture^Riley||19610203\r"
        "ORC|RE|ORD-1|LAB-1\r"
        "OBR|1|ORD-1|LAB-1|SPO2^Overnight oximetry|||20261202220000"
        "|||||||||||||||20261203080000|||F\r"
        "OBX|1|NM|SPO2MIN^Lowest saturation||84|%|88-100|L|||F\r"
        "OBX|2|CWE|RES^Result||POS^Positive^L||||||F\r"
        "NTE|1||Read by the sleep lab.\r"
        "OBR|2|ORD-2||HR^Heart rate|||||||||||||||||||||P\r"
        "OBX|1|NM|HR^Mean||62|/min|||||P\r"
    )
    found = read_results(parse(text))
    assert len(found) == 2
    first = found[0]
    assert first.external_id == "LAB-1" and first.test_name == "Overnight oximetry"
    assert first.status == "final" and first.notes == ("Read by the sleep lab.",)
    assert first.reported_at == datetime(2026, 12, 3, 8, 0, tzinfo=UTC)
    assert first.observations[0].value == "84" and first.observations[0].flag == "L"
    assert first.observations[1].value == "Positive"
    assert found[1].external_id == "ORD-2" and found[1].status == "preliminary"


def test_messages_written_for_a_partner() -> None:
    person = PersonOut("c-1", {"first_name": "Riley", "last_name": "Fixture"}, "900100")
    siu = parse(
        siu_message(
            Party(sending_facility="CLIENT", receiving_application="EHR"),
            event="S15",
            control_id="C2",
            at=AT,
            appointment=AppointmentOut("a-1", AT, 45, "cancelled", "F-9", "Fitting", "", "r-1"),
            person=person,
        )
    )
    assert siu.get("SCH-1") == "a-1" and siu.get("SCH-2") == "F-9"
    assert siu.get("SCH-25") == "Cancelled" and siu.get("SCH-9") == "45"
    assert siu.get("PID-3") == "c-1" and siu.first("AIG") is not None
    pid = siu.first("PID")
    assert pid is not None and pid.value(3, 1, rep=2) == "900100"

    oru = parse(
        oru_message(
            Party(),
            control_id="C3",
            at=AT,
            result=ResultFacts(
                "",
                "",
                "",
                "SPO2",
                "Oximetry",
                "corrected",
                AT,
                None,
                (Observation("MIN", "Lowest", "84", units="%", flag="L"),),
                ("note",),
            ),
            result_id="r-9",
            person=person,
        )
    )
    assert oru.get("OBR-25") == "C" and oru.get("OBX-5") == "84" and oru.get("OBX-2") == "NM"
    assert oru.get("NTE-3") == "note"

    dft = parse(
        dft_message(
            Party(),
            control_id="C4",
            at=AT,
            person=person,
            charges=ChargesOut(
                "o-1",
                "1001",
                (ChargeOut("ch-1", "E0601", 1, 125050, "2026-12-01", ("NU", "KX")),),
            ),
        )
    )
    ft1 = dft.first("FT1")
    assert ft1 is not None and dft.trigger == "P03"
    assert ft1.value(7) == "E0601" and ft1.value(11) == "1250.50" and ft1.value(11, 2) == "USD"
    assert ft1.value(26, rep=2) == "KX" and ft1.value(23) == "1001"


def test_hl7_settings_are_checked() -> None:
    found = hl7_settings({"transport": "https", "url": "https://partner.example.test/hl7"})
    assert found.transport == "https" and found.confirm_matches and found.send_scope == "linked"
    with pytest.raises(ValidationError, match="transport"):
        hl7_settings({"transport": "ftp"})
    with pytest.raises(ValidationError, match="https"):
        hl7_settings({"url": "http://partner.example.test"})
    with pytest.raises(ValidationError, match="port"):
        hl7_settings({"port": 70000})
    with pytest.raises(ValidationError, match="time_zone"):
        hl7_settings({"time_zone": "Mars/Base"})
    with pytest.raises(ValidationError, match="resource_id"):
        hl7_settings({"resource_id": "not an id"})


def test_a_typed_result_needs_a_test_and_values() -> None:
    facts = ResultFacts("", "", "", "", " ", "final", None, None)
    with pytest.raises(ValidationError, match="test"):
        clean_result(facts)
    with pytest.raises(ValidationError):
        clean_result(
            ResultFacts(
                "", "", "", "", "Oximetry", "final", None, None, (Observation("", "x", ""),)
            )
        )
