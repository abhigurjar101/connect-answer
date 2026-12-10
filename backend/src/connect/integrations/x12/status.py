"""The 276 claim status request (005010X212), from the public guide's loop structure:

    2000A payer HL 20                NM1*PR
    2000B information receiver HL 21 NM1*41 (the client, by its id at the clearinghouse)
    2000C service provider HL 19     NM1*1P with the NPI
    2000D subscriber HL 22           DMG (when the patient), NM1*IL
    2000E dependent HL 23            DMG, NM1*QC (only when the patient is not the subscriber)
    2200D/E claim                    TRN*1 (our claim number), REF*1K, REF*EJ, AMT*T3, DTP*472

Each request gets its own payer HL so a file may ask several payers.
"""

from __future__ import annotations

from collections.abc import Sequence

from connect.integrations.ports import ClaimPerson, ClaimStatusRequest, EdiEnvelope
from connect.integrations.x12.syntax import SegmentWriter, amount, ccyymmdd, write_interchange

STATUS_REQUEST = "005010X212"


def _demographics(writer: SegmentWriter, person: ClaimPerson) -> None:
    if person.birth_date is None:
        return
    gender = person.gender.upper() if person.gender.upper() in ("M", "F") else "U"
    writer.add("DMG", "D8", ccyymmdd(person.birth_date), gender)


def write_status_requests(requests: Sequence[ClaimStatusRequest], *, envelope: EdiEnvelope) -> str:
    if not requests:
        raise ValueError("A status request file needs at least one claim.")
    writer = SegmentWriter()
    writer.add("ST", "276", "0001", STATUS_REQUEST)
    stamp = envelope.created_at
    writer.add(
        "BHT", "0010", "13", str(envelope.control_number), stamp.strftime("%Y%m%d"),
        stamp.strftime("%H%M"),
    )  # fmt: skip
    hl = 0
    for request in requests:
        hl += 1
        payer_hl = hl
        writer.add("HL", str(hl), "", "20", "1")
        writer.add(
            "NM1", "PR", "2", request.payer_name or request.payer_id, "", "", "", "", "PI",
            request.payer_id,
        )  # fmt: skip
        hl += 1
        receiver_hl = hl
        writer.add("HL", str(hl), str(payer_hl), "21", "1")
        writer.add("NM1", "41", "2", request.billing_name, "", "", "", "", "46", envelope.sender_id)
        hl += 1
        provider_hl = hl
        writer.add("HL", str(hl), str(receiver_hl), "19", "1")
        writer.add(
            "NM1", "1P", "2", request.billing_name, "", "", "", "", "XX", request.billing_npi
        )
        hl += 1
        subscriber_hl = hl
        dependent = request.patient
        writer.add("HL", str(hl), str(provider_hl), "22", "1" if dependent else "0")
        if dependent is None:
            _demographics(writer, request.subscriber)
        subscriber = request.subscriber
        writer.add(
            "NM1", "IL", "1", subscriber.last_name, subscriber.first_name, subscriber.middle_name,
            "", "", "MI", request.member_id,
        )  # fmt: skip
        if dependent is not None:
            hl += 1
            writer.add("HL", str(hl), str(subscriber_hl), "23")
            _demographics(writer, dependent)
            writer.add(
                "NM1", "QC", "1", dependent.last_name, dependent.first_name,
                dependent.middle_name,
            )  # fmt: skip
        writer.add("TRN", "1", request.claim_number)
        if request.payer_claim_number.strip():
            writer.add("REF", "1K", request.payer_claim_number)
        writer.add("REF", "EJ", request.claim_number)
        writer.add("AMT", "T3", amount(request.total_cents))
        if request.service_to != request.service_from:
            writer.add(
                "DTP", "472", "RD8",
                f"{ccyymmdd(request.service_from)}-{ccyymmdd(request.service_to)}",
            )  # fmt: skip
        else:
            writer.add("DTP", "472", "D8", ccyymmdd(request.service_from))
    return write_interchange(envelope, functional_code="HR", transaction=writer)
