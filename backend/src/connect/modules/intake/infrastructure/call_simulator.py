"""A stand-in for Voice AI calls on a developer's machine only (`env == "local"`).

`SimulatedVoice` places no call. It plays a scripted transcript for each purpose, so the
whole flow (queue, place, read, check, confirm) can be seen and tested. The last digit of
the number picks the story: 0 no answer, 9 the call fails, 8 the patient gives another
name, anything else a good call. `RuleCallExtractor` reads those scripted calls with fixed
patterns where no model is connected; it is a stand-in for the model, not a reader of real
calls.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from connect.integrations.ports import CallLine, CallReport, OutboundCall
from connect.modules.intake.domain.calls import OUTCOMES, CallPurpose, FieldDef, Proposed, Turn
from connect.platform.common.ids import new_id


def _us_date(iso: str) -> str:
    found = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", iso)
    return f"{found[2]}/{found[3]}/{found[1]}" if found else iso


def _first_option(instructions: str) -> str:
    for line in instructions.splitlines():
        if line.strip().startswith("- "):
            return line.strip().removeprefix("- ").strip()
    return ""


def _patient(call: OutboundCall, wrong: bool) -> tuple[CallLine, ...]:
    name = "Jordan Nobody" if wrong else call.rehearsal.get("name", "")
    born = "01/02/1990" if wrong else _us_date(call.rehearsal.get("dob", ""))
    option = _first_option(call.instructions)
    return (
        CallLine("assistant", call.first_message),
        CallLine("callee", f"This is {name}, born {born}."),
        CallLine("assistant", f"Thank you. I am calling to set up a visit. I have {option}."),
        CallLine("callee", "That works for me."),
        CallLine("assistant", f"You chose {option}. Is that right?"),
        CallLine("callee", "Yes, that's right."),
        CallLine("assistant", "Please say the street address and ZIP code for the visit."),
        CallLine("callee", f"It is {call.rehearsal.get('address', '')}."),
        CallLine("assistant", "Thank you. Goodbye."),
    )


def _payer_auth(call: OutboundCall) -> tuple[CallLine, ...]:
    return (
        CallLine("callee", "Thank you for calling provider services, this is Dana."),
        CallLine("assistant", call.first_message),
        CallLine("callee", "That request was approved. The approval number is AUTH778812."),
        CallLine("assistant", "What are the dates and units?"),
        CallLine("callee", "It runs from 12/01/2026 to 05/31/2027 for 1 unit."),
        CallLine("assistant", "Thank you. May I have a reference number for this call?"),
        CallLine("callee", "Your call reference number is CALL55120."),
    )


def _payer_benefits(call: OutboundCall) -> tuple[CallLine, ...]:
    return (
        CallLine("callee", "Thank you for calling provider services, this is Dana."),
        CallLine("assistant", call.first_message),
        CallLine("callee", "Yes, the coverage is active today."),
        CallLine("assistant", "What are the coinsurance, deductible and out-of-pocket?"),
        CallLine(
            "callee",
            "Coinsurance is 20 percent, the deductible left is 150 dollars and the "
            "out-of-pocket left is 1200 dollars.",
        ),
        CallLine("assistant", "May I have a reference number for this call?"),
        CallLine("callee", "Your call reference number is CALL55121."),
    )


class SimulatedVoice:
    """Implements `OutboundVoice` on a developer's machine. Nothing leaves it."""

    def __init__(self) -> None:
        self._reports: dict[str, CallReport] = {}
        self.placed: list[OutboundCall] = []

    def start(self, call: OutboundCall) -> str:
        self.placed.append(call)
        call_id = f"sim-call-{new_id()}"
        last = call.to[-1:] if call.to else ""
        purpose = call.metadata.get("purpose", "")
        if last == "0":
            report = CallReport(progress="no_answer", ended_reason="customer-did-not-answer")
        elif last == "9":
            report = CallReport(progress="failed", ended_reason="simulated-failure")
        elif purpose == "patient_schedule":
            lines = _patient(call, wrong=last == "8")
            report = CallReport("ended", lines, recording=f"sim-recording-{call_id}")
        elif purpose == "payer_benefits":
            report = CallReport("ended", _payer_benefits(call), f"sim-recording-{call_id}")
        else:
            report = CallReport("ended", _payer_auth(call), f"sim-recording-{call_id}")
        self._reports[call_id] = report
        return call_id

    def report(self, provider_call_id: str) -> CallReport:
        return self._reports.get(provider_call_id, CallReport(progress="failed"))


_PATTERNS: dict[str, tuple[re.Pattern[str], int]] = {
    "spoke_to": (re.compile(r"this is ([A-Z][a-z]+)\.?$"), 1),
    "number": (re.compile(r"approval number is (\w+)"), 1),
    "starts": (re.compile(r"from (\d{2}/\d{2}/\d{4}) to"), 1),
    "ends": (re.compile(r"to (\d{2}/\d{2}/\d{4})"), 1),
    "units": (re.compile(r"for (\d+) unit"), 1),
    "reference": (re.compile(r"reference number is (\w+)"), 1),
    "coinsurance": (re.compile(r"Coinsurance is (\d+)"), 1),
    "deductible": (re.compile(r"deductible left is (\d+)"), 1),
    "out_of_pocket": (re.compile(r"out-of-pocket left is (\d+)"), 1),
    "spoken_name": (re.compile(r"^This is ([A-Za-z' -]+), born"), 1),
    "spoken_dob": (re.compile(r"born (\d{2}/\d{2}/\d{4})"), 1),
    "address": (re.compile(r"^It is (.+?)\.?$"), 1),
}


class RuleCallExtractor:
    """Implements `CallExtractor` for the simulator's scripted calls, where no model is
    connected on a developer's machine."""

    def extract(
        self, *, purpose: CallPurpose, lines: Sequence[Turn], fields: Sequence[FieldDef]
    ) -> list[Proposed]:
        del purpose
        found: list[Proposed] = []
        for defn in fields:
            proposal = self._one(defn.name, lines)
            if proposal is not None:
                found.append(proposal)
        return found

    def _one(self, name: str, lines: Sequence[Turn]) -> Proposed | None:
        if name == "chosen_time":
            for line in lines:
                hit = re.match(r"You chose (.+)\. Is that right\?", line.text)
                if line.speaker == "assistant" and hit:
                    return Proposed(name, hit[1], f"You chose {hit[1]}")
            return None
        callee = [line.text for line in lines if line.speaker == "callee"]
        if name == "outcome":
            for text in callee:
                for outcome in OUTCOMES:
                    if outcome.replace("_", " ") in text.casefold():
                        return Proposed(name, outcome, text)
            return None
        if name == "active":
            for text in callee:
                if "coverage is active" in text:
                    return Proposed(name, "yes", text)
            return None
        pattern = _PATTERNS.get(name)
        if pattern is None:
            return None
        for text in callee:
            hit = pattern[0].search(text)
            if hit:
                return Proposed(name, hit[pattern[1]], text)
        return None
