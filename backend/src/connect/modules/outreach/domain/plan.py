"""From materials to a Campaign Plan proposal: one campaign per audience, its emails, who
is held and why, and only the questions the plan cannot be finished without.

The proposal is checked by code before anything is saved (`validate`): every email must be
usable as a Sam template (subject, length, known merge fields), every campaign needs at
least one email or a stated reason why it is held, and the numbers must be within limits.

Pure: no database, no web framework.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from typing import cast
from uuid import NAMESPACE_URL, uuid5

from connect.modules.outreach.domain.campaign import (
    DEFAULT_MINIMUM,
    MAX_DELAY,
    MAX_PER_DAY,
    MAX_STEPS,
    Purpose,
)
from connect.modules.outreach.domain.eligibility import Candidate, Verdict, check
from connect.modules.outreach.domain.materials import (
    KINDS,
    DraftEmail,
    Group,
    Materials,
    Person,
    Question,
    match_documents,
)
from connect.modules.outreach.domain.template import EmailTemplate, clean_template
from connect.platform.common.errors import ValidationError

DEFAULT_NEW_PER_DAY = 5
DEFAULT_DELAY = 5
DEFAULT_CLOSURE = 5

AI_HOLD = "Sam wrote these emails from your Brain. Read and approve them before anything is sent."
NO_EMAILS_HOLD = "No emails yet for this group. Add them, or ask Sam to draft them."
RECRUITING_HOLD = (
    "This looks like recruiting or advisory outreach, not sales. It needs its own wording and "
    "your go-ahead."
)


@dataclass(frozen=True, slots=True)
class PlannedEmail:
    order: int
    subject: str
    body: str
    signature: str = ""
    # With placeholders turned into merge fields, shown beside the original.
    merged_subject: str = ""
    merged_body: str = ""
    placeholders: tuple[str, ...] = ()
    unknown_placeholders: tuple[str, ...] = ()
    dates: tuple[date, ...] = ()
    valid_until: date | None = None
    source_document: str = ""
    ai_written: bool = False
    mentions_scheduling: bool = False


@dataclass(frozen=True, slots=True)
class PlannedContact:
    person: Person
    verdict: Verdict


@dataclass(frozen=True, slots=True)
class PlannedCampaign:
    name: str
    purpose: Purpose
    audience_rule: str
    group: str
    contacts: tuple[PlannedContact, ...]
    backups: tuple[Person, ...]
    emails: tuple[PlannedEmail, ...]
    delay: int
    delay_unit: str
    source_document: str = ""
    # True when Sam must draft the emails (no document for this group).
    needs_draft: bool = False
    hold_reason: str = ""
    warnings: tuple[str, ...] = ()
    # From Sam's strategy (Level 2): what this audience gets, from the Brain's facts, and
    # how many emails to draft. Empty and 0 for a plan the client wrote.
    value: str = ""
    steps: int = 0

    @property
    def eligible(self) -> int:
        return sum(1 for item in self.contacts if item.verdict.eligible)

    @property
    def held(self) -> int:
        return sum(1 for item in self.contacts if not item.verdict.eligible)

    @property
    def ready(self) -> bool:
        return not self.hold_reason and bool(self.emails) and self.eligible > 0


@dataclass(frozen=True, slots=True)
class Proposal:
    campaigns: tuple[PlannedCampaign, ...]
    questions: tuple[Question, ...]
    warnings: tuple[str, ...]
    summary: str
    new_per_day: int
    total_per_day: int
    files: tuple[tuple[str, str], ...] = ()
    # Contacts that are in the file but whose row the file marks as not ready.
    not_ready: int = 0
    unused_documents: tuple[str, ...] = field(default_factory=tuple)
    # Sam's strategy as JSON (`domain/strategy.Strategy`), when it proposed one.
    strategy: str = ""


@dataclass(frozen=True, slots=True)
class Known:
    """What the organization already knows about one address."""

    status: str = "active"
    already_emailed: bool = False
    other_campaign: str = ""


def _number(value: str, *, low: int, high: int) -> int | None:
    try:
        number = int(value.strip())
    except ValueError, AttributeError:
        return None
    return number if low <= number <= high else None


def _words(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


_NUMBERS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six"}


def _say(count: int) -> str:
    return _NUMBERS.get(count, str(count))


def _emails_from(draft: DraftEmail, document: str) -> PlannedEmail:
    return PlannedEmail(
        order=draft.order,
        subject=draft.subject,
        body=draft.body,
        signature=draft.signature,
        merged_subject=draft.merged_subject,
        merged_body=draft.merged_body,
        placeholders=draft.placeholders,
        unknown_placeholders=draft.unknown_placeholders,
        dates=draft.dates,
        valid_until=draft.valid_until,
        source_document=document,
        mentions_scheduling=draft.mentions_scheduling,
    )


def propose(
    materials: Materials,
    *,
    known: dict[str, Known],
    answers: dict[str, str],
    booking_url: str,
    legal_gaps: tuple[str, ...],
    daily_cap: int,
) -> Proposal:
    """The plan Sam proposes. Each group with a matching document gets that document's
    emails, exactly; each group without gets a draft from the Brain later (held); a group
    that looks like recruiting is held with its own purpose."""
    hints = materials.hints
    new_per_day = _number(answers.get("new_per_day", ""), low=1, high=MAX_PER_DAY) or (
        hints.new_per_day if hints.new_per_day and hints.new_per_day <= MAX_PER_DAY else None
    )
    delay = _number(answers.get("delay", ""), low=1, high=MAX_DELAY) or hints.delay
    unit = answers.get("delay_unit", "") or hints.delay_unit or "business"
    if unit not in ("business", "calendar"):
        unit = "business"
    total_per_day = min(
        hints.total_per_day or max(daily_cap, new_per_day or DEFAULT_NEW_PER_DAY), MAX_PER_DAY
    )
    questions: list[Question] = []
    warnings: list[str] = list(materials.problems)

    named_groups = [group.name for group in materials.groups]
    chosen: dict[str, str] = {}
    for document in materials.documents:
        wanted = answers.get(f"document:{document.name}", "").strip()
        if wanted and wanted in named_groups:
            chosen[wanted] = document.name
    remaining_groups = [name for name in named_groups if name not in chosen]
    remaining_docs = [item for item in materials.documents if item.name not in chosen.values()]
    for match in match_documents(remaining_groups, remaining_docs):
        chosen[match.group] = match.document
    unused = tuple(item.name for item in materials.documents if item.name not in chosen.values())
    for name in unused:
        if named_groups:
            questions.append(
                Question(
                    key=f"document:{name}",
                    text=f'Which group are the emails in "{name}" for?',
                    suggestion=next((group for group in named_groups if group not in chosen), ""),
                )
            )
    by_name = {item.name: item for item in materials.documents}

    any_scheduling = False
    many_steps = False
    campaigns: list[PlannedCampaign] = []
    used: dict[str, str] = {
        email: item.other_campaign for email, item in known.items() if item.other_campaign
    }
    for group in materials.groups:
        document = by_name.get(chosen.get(group.name, ""))
        emails = (
            tuple(_emails_from(draft, document.name) for draft in document.emails)
            if document
            else ()
        )[:MAX_STEPS]
        if len(emails) > 1:
            many_steps = True
        any_scheduling = any_scheduling or any(item.mentions_scheduling for item in emails)
        purpose: Purpose = "recruiting" if group.recruiting else "sales"
        hold = ""
        if group.recruiting:
            hold = RECRUITING_HOLD
        elif not emails:
            hold = AI_HOLD
        contacts = _contacts(group, known=known, used=used)
        group_warnings = list(group.warnings)
        if group.recruiting:
            group_warnings.append(group.recruiting)
        for email in emails:
            if email.unknown_placeholders:
                group_warnings.append(
                    f"Email {email.order} has blanks Sam cannot fill: "
                    f"{', '.join(email.unknown_placeholders)}. Edit them before launch."
                )
        name = group.name or (document.name if document else "Campaign")
        campaigns.append(
            PlannedCampaign(
                name=name[:80],
                purpose=purpose,
                audience_rule=(
                    f'{materials.group_column or "group"} = "{group.name}"' if group.name else ""
                ),
                group=group.name,
                contacts=contacts,
                backups=group.backups,
                emails=emails,
                delay=delay or DEFAULT_DELAY,
                delay_unit=unit,
                source_document=document.name if document else "",
                needs_draft=not emails,
                hold_reason=hold,
                warnings=tuple(group_warnings),
            )
        )

    if new_per_day is None:
        questions.append(
            Question(
                key="new_per_day",
                text="How many new contacts should Sam start each day?",
                suggestion=str(DEFAULT_NEW_PER_DAY),
            )
        )
    if many_steps and delay is None:
        questions.append(
            Question(
                key="delay",
                text="How many business days should Sam wait between emails?",
                suggestion=str(DEFAULT_DELAY),
            )
        )
    if any_scheduling and not booking_url and not answers.get("booking_url", "").strip():
        questions.append(
            Question(
                key="booking_url",
                text=(
                    "Your emails ask for a call. Which link should people use to book a time? "
                    "Leave it empty if they should just reply."
                ),
            )
        )
    if legal_gaps and not answers.get("mailing_address", "").strip():
        questions.append(
            Question(
                key="mailing_address",
                text=(
                    "Which postal address goes at the bottom of every email? The law requires "
                    "one, and Sam will not send without it."
                ),
            )
        )
    not_ready = sum(
        1 for group in materials.groups for person in group.people if not person.file_ready
    )
    proposal = Proposal(
        campaigns=tuple(campaigns),
        questions=tuple(questions),
        warnings=tuple(warnings),
        summary="",
        new_per_day=new_per_day or DEFAULT_NEW_PER_DAY,
        total_per_day=max(total_per_day, new_per_day or DEFAULT_NEW_PER_DAY),
        files=materials.files,
        not_ready=not_ready,
        unused_documents=unused,
    )
    return Proposal(
        campaigns=proposal.campaigns,
        questions=proposal.questions,
        warnings=proposal.warnings,
        summary=summarize(proposal),
        new_per_day=proposal.new_per_day,
        total_per_day=proposal.total_per_day,
        files=proposal.files,
        not_ready=proposal.not_ready,
        unused_documents=proposal.unused_documents,
    )


def _contacts(
    group: Group, *, known: dict[str, Known], used: dict[str, str]
) -> tuple[PlannedContact, ...]:
    """Each person's verdict, in file order. A person in two groups of the same file
    counts as in the first one's campaign for the second (one campaign per person)."""
    candidates: list[Candidate] = []
    for person in group.people:
        email = person.email.lower()
        seen = known.get(email, Known())
        candidates.append(
            Candidate(
                key=uuid5(NAMESPACE_URL, f"{group.name}|{person.row}|{email}"),
                email=person.email,
                status=seen.status,
                certainty=person.certainty,
                notes=person.notes,
                file_ready=person.file_ready,
                file_status=person.file_status,
                is_backup=person.is_backup,
                already_emailed=seen.already_emailed,
                other_campaign=used.get(email, "") or seen.other_campaign,
            )
        )
    verdicts = check(candidates, minimum=DEFAULT_MINIMUM, org_limit=1)
    for person, verdict in zip(group.people, verdicts, strict=True):
        if verdict.eligible and person.email:
            used.setdefault(person.email.lower(), group.name or "this plan")
    return tuple(
        PlannedContact(person=person, verdict=verdict)
        for person, verdict in zip(group.people, verdicts, strict=True)
    )


def summarize(proposal: Proposal) -> str:
    """What Sam says back, like a colleague would: counts, what is held and why, and how
    many questions are left."""
    people = sum(len(item.contacts) for item in proposal.campaigns)
    groups = len(proposal.campaigns)
    with_emails = [item for item in proposal.campaigns if item.emails]
    parts: list[str] = []
    if groups == 0:
        return "I did not find any contacts yet. Add a contacts file or paste the list."
    parts.append(
        f"{_words(people, 'contact')} in {_say(groups)} group{'s' if groups != 1 else ''}."
    )
    if with_emails:
        kinds = [
            f"a {len(item.emails)}-email series" if len(item.emails) > 1 else "a single email"
            for item in with_emails
        ]
        listed = kinds[0] if len(kinds) == 1 else f"{', '.join(kinds[:-1])} and {kinds[-1]}"
        parts.append(f"You gave me emails for {_say(len(with_emails))} of them: {listed}.")
    held_groups = [item for item in proposal.campaigns if item.hold_reason]
    if held_groups:
        drafted = [
            item for item in held_groups if item.needs_draft and item.purpose != "recruiting"
        ]
        recruiting = [item for item in held_groups if item.purpose == "recruiting"]
        line = f"I've held {_say(len(held_groups))} group{'s' if len(held_groups) != 1 else ''}"
        reasons: list[str] = []
        if drafted:
            reasons.append(
                f"{_say(len(drafted))} with no emails (I'll draft them from your Brain for "
                "you to approve)"
            )
        if recruiting:
            reasons.append(f"{_say(len(recruiting))} that looks like recruiting rather than sales")
        parts.append(line + (": " + " and ".join(reasons) if reasons else "") + ".")
    ready = [
        contact
        for item in proposal.campaigns
        for contact in item.contacts
        if contact.person.file_ready
    ]
    flagged = sum(1 for contact in ready if contact.verdict.rule == "notes")
    guesses = sum(1 for contact in ready if contact.verdict.rule == "certainty")
    if ready and flagged:
        parts.append(
            f"{flagged} of the {len(ready)} ready contacts have notes saying to check first; "
            "I've held them too."
        )
    if guesses:
        parts.append(
            f"{guesses} {'address is a guess' if guesses == 1 else 'addresses are guesses'}, "
            f"so I've held {'it' if guesses == 1 else 'them'}."
        )
    if proposal.not_ready:
        parts.append(
            f"{proposal.not_ready} {'row is' if proposal.not_ready == 1 else 'rows are'} marked "
            "not ready in the file and stay held."
        )
    eligible = sum(item.eligible for item in proposal.campaigns)
    parts.append(f"{_words(eligible, 'contact')} can start once you approve.")
    count = len(proposal.questions)
    if count:
        parts.append(
            f"{_say(count).capitalize()} question{'s' if count != 1 else ''} before I can "
            "plan the schedule."
        )
    return " ".join(parts)


def validate(proposal: Proposal) -> None:
    """Refuse a plan that cannot be saved as it is. Never repairs it."""
    if not proposal.campaigns:
        raise ValidationError("the plan has no campaigns: add a contacts file")
    if not 1 <= proposal.new_per_day <= MAX_PER_DAY:
        raise ValidationError("new contacts a day is out of range")
    for campaign in proposal.campaigns:
        if not campaign.emails and not campaign.hold_reason:
            raise ValidationError(f'"{campaign.name}" has no emails and no reason it is held')
        if len(campaign.emails) > MAX_STEPS:
            raise ValidationError(f'"{campaign.name}" has more than {MAX_STEPS} emails')
        if not 0 <= campaign.delay <= MAX_DELAY:
            raise ValidationError("a wait between emails is out of range")
        for email in campaign.emails:
            if not email.subject.strip():
                raise ValidationError(
                    f'Email {email.order} for "{campaign.name}" has no subject line. Add '
                    '"Subject:" above it in the document.'
                )
            # The original as a template: merge fields Sam does not know are refused.
            clean_template(subject=email.subject, body=email.body)


# What a language model may hand back. Checked strictly: anything else is refused, never
# repaired.

MAX_DRAFTS = 4


def parse_kind(raw: str) -> str | None:
    """A file kind from a model's answer: exactly `{"kind": "<one of KINDS>"}`. None when
    the answer is anything else."""
    try:
        data = json.loads(raw.strip())
    except ValueError:
        return None
    if not isinstance(data, dict) or set(cast(dict[str, object], data)) != {"kind"}:
        return None
    kind = cast(dict[str, object], data)["kind"]
    return kind if isinstance(kind, str) and kind in KINDS else None


def parse_drafts(raw: str) -> tuple[EmailTemplate, ...]:
    """Emails a model drafted: exactly `{"emails": [{"subject": "...", "body": "..."}]}`
    with 1 to `MAX_DRAFTS` emails, each a valid Sam email (known merge fields only).
    Raises `ValidationError` for anything else."""
    refused = ValidationError("Sam could not draft these emails this time.")
    try:
        data = json.loads(raw.strip())
    except ValueError as exc:
        raise refused from exc
    if not isinstance(data, dict) or set(cast(dict[str, object], data)) != {"emails"}:
        raise refused
    emails = cast(dict[str, object], data)["emails"]
    if not isinstance(emails, list) or not 1 <= len(cast(list[object], emails)) <= MAX_DRAFTS:
        raise refused
    found: list[EmailTemplate] = []
    for item in cast(list[object], emails):
        if not isinstance(item, dict) or set(cast(dict[str, object], item)) != {"subject", "body"}:
            raise refused
        entry = cast(dict[str, object], item)
        subject, body = entry["subject"], entry["body"]
        if not isinstance(subject, str) or not isinstance(body, str):
            raise refused
        try:
            found.append(clean_template(subject=subject, body=body))
        except ValidationError as error:
            raise ValidationError(f"Sam's draft was not usable ({error.message}).") from error
    return tuple(found)
