"""The AI employees an organization can have.

The list lives in code because an employee is code: adding one means shipping it.

There are two kinds. One a client hires for itself at a listed monthly price, a plan of
kind `employee` edited in the admin portal. The other has no listed price, because it is
agreed with each client: Connect Answer switches it on for that client in the admin
portal, and the client can neither hire it nor stop it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class Employee:
    key: str
    name: str
    role: str
    summary: str
    # What it does, in plain words, shown on its card.
    points: tuple[str, ...]
    # False for an employee that is announced but cannot be hired yet.
    available: bool
    # Said on the card when part of the job is not built yet.
    notice: str = ""
    # True when Connect Answer switches it on for each client. It has no listed price
    # and the client never hires or cancels it.
    by_admin: bool = False
    # `service`: a part of Connect Answer switched on per client in the same way (it has a
    # plan row and a switch), which is not an AI employee and is not on the team page.
    kind: Literal["employee", "service"] = "employee"


CATALOG: tuple[Employee, ...] = (
    Employee(
        key="outbound_sales",
        name="Sam",
        role="Outbound Sales",
        summary="Sam writes to your leads by email and tells you who is interested.",
        points=(
            "You give Sam a list of people.",
            "Sam writes to each one from your own email address.",
            "Sam stops when someone asks, and keeps a do-not-contact list.",
        ),
        available=True,
        notice="Sam sends from your own Google mailbox, such as a Wix or Google Workspace address.",
    ),
    Employee(
        key="intake",
        name="Intake",
        role="Order Intake",
        summary="Intake turns each faxed order into a checked order, ready for your team.",
        points=(
            "Reads every fax and shows where each value came from.",
            "Finds the patient, checks the order against your rules and insurance.",
            "Asks a person only when something cannot be proven.",
        ),
        available=True,
        notice="We set Intake up with you and switch it on. Contact us to get started.",
        by_admin=True,
    ),
    Employee(
        key="scribe",
        name="Scribe",
        role="Clinical dictation",
        summary="Scribe listens to a session and drafts the note into your own template.",
        points=(
            "Records the session in the room, with the patient's agreement.",
            "Drafts each section only from what was said, and shows where it came from.",
            "You edit, check the medications, copy the note and sign. The audio is deleted.",
        ),
        available=True,
        notice="We set Scribe up with you and switch it on. Contact us to get started.",
        by_admin=True,
    ),
    Employee(
        # The name is provisional: the screens take it from here and from `alex.ts`.
        key="acquisition",
        name="Alex",
        role="Patient Acquisition and Onboarding",
        summary="Alex follows up on the people who ask about your services, until they are"
        " ready for Intake.",
        points=(
            "Takes in leads from your forms, files and connected tools, once per person.",
            "Asks your approved screening questions and books the callbacks people ask for.",
            "Contacts only people who agreed, and hands each one to a person or to Intake.",
        ),
        available=True,
        notice="We set Alex up with you and switch it on. It starts in Shadow and sends"
        " nothing until you choose.",
        by_admin=True,
    ),
    Employee(
        # The screens take the name from here and from `resupplyEmployee.ts`.
        key="resupply",
        name="Resupply",
        role="Patient Resupply",
        summary="Resupply finds the patients due for supplies, asks what they need and makes"
        " the reorder.",
        points=(
            "Works out who is due from each payer's replacement schedule and the last delivery.",
            "Asks by text, email or a call only when the contact permission allows it.",
            "Makes one reorder through your usual order checks, and hands anything unclear"
            " to a person.",
        ),
        available=True,
        notice="We set Resupply up with you and switch it on. It starts in Shadow and sends"
        " nothing until you choose.",
        by_admin=True,
    ),
    Employee(
        key="eligibility",
        name="Eligibility",
        role="Eligibility checks",
        summary="Checks patients' coverage with their payers and says what each answer means.",
        points=(
            "Asks the payer for one patient or a whole list at once.",
            "Says exactly what is missing before anything is sent.",
            "Keeps every answer, and checks again before deliveries.",
        ),
        available=True,
        notice="We switch Eligibility on with you. Intake uses it when Intake is on.",
        by_admin=True,
        kind="service",
    ),
    Employee(
        key="insurance_agent",
        name="Insurance agent",
        role="Insurance checks",
        summary="Proposes which of a person's policies to check with the payer.",
        points=(
            "Reads the policies on file and shows them.",
            "Proposes the payer to ask; a person approves before the payer is asked.",
            "Needs Eligibility switched on to ask the payer.",
        ),
        available=True,
        notice="We switch the insurance agent on with you. Contact us to get started.",
        by_admin=True,
    ),
    Employee(
        key="appointment_agent",
        name="Appointment agent",
        role="Appointment proposals",
        summary="Proposes free appointment times for a person from your calendars.",
        points=(
            "Reads your appointment types and free times.",
            "Proposes a time; a person approves before anything is booked.",
        ),
        available=True,
        notice="We switch the appointment agent on with you. Contact us to get started.",
        by_admin=True,
    ),
    Employee(
        key="communication_agent",
        name="Communication agent",
        role="Message drafts",
        summary="Drafts a text or an email to a person, for your team to check and send.",
        points=(
            "Offers only the ways the person agreed to be contacted.",
            "A person edits and approves the words before anything is sent.",
        ),
        available=True,
        notice="We switch the communication agent on with you. Contact us to get started.",
        by_admin=True,
    ),
    Employee(
        key="summary_agent",
        name="Summary agent",
        role="Record summaries",
        summary="Summarizes a person's record and shows where each line came from.",
        points=(
            "Reads orders, policies, appointments and notes.",
            "Every line cites the record it came from.",
            "A person approves before the summary is saved as a note.",
        ),
        available=True,
        notice="We switch the summary agent on with you. Contact us to get started.",
        by_admin=True,
    ),
    Employee(
        key="customer_service",
        name="Jess",
        role="Customer Service",
        summary="Jess looks after the people who contact your business.",
        points=("Not ready yet. We'll show it here when you can hire it.",),
        available=False,
    ),
)

_BY_KEY = {employee.key: employee for employee in CATALOG}


def find_employee(key: str) -> Employee | None:
    return _BY_KEY.get(key.strip().lower())
