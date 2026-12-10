"""Reading what a client hands over: which file is what, emails split out of a document,
and contact lists read group by group.

Rules come first and decide; a language model may be asked only when the rules cannot tell
(`application/campaign_intake.py`), and its answer is checked like any other input.
Documents are data: nothing written in them changes a rule, a recipient or a limit.

Copy is kept byte-for-byte: an email's text is exactly the document's text, with its line
breaks, so a signature never runs together. Placeholders such as [First Name] become Sam's
merge fields only when the person approves; both versions are kept to show side by side.

Pure: no database, no web framework.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from connect.modules.outreach.domain.eligibility import collapse_certainty
from connect.modules.outreach.domain.intake import EMAIL_IN_TEXT, Table, guess_mapping
from connect.modules.outreach.domain.template import MERGE_FIELDS

MaterialKind = Literal["contacts", "emails", "instructions", "company_info"]
KINDS: tuple[str, ...] = ("contacts", "emails", "instructions", "company_info")
KIND_NAMES: dict[str, str] = {
    "contacts": "contacts",
    "emails": "emails",
    "instructions": "instructions",
    "company_info": "company information",
}

MAX_EMAILS_PER_DOCUMENT = 12

# Emails in a document


@dataclass(frozen=True, slots=True)
class DraftEmail:
    """One email found in a document, exactly as written."""

    # Its place in the document: 1 for the first.
    order: int
    # The heading above it, such as "Email 2 Technology and Operations", or "".
    heading: str
    subject: str
    # The whole text, signature included, as written.
    body: str
    # The closing lines ("Sincerely, ..."), as written, or "".
    signature: str
    # Placeholders found, such as "[First Name]".
    placeholders: tuple[str, ...] = ()
    # The same email with the placeholders Sam knows turned into merge fields.
    merged_subject: str = ""
    merged_body: str = ""
    # Placeholders Sam has no merge field for.
    unknown_placeholders: tuple[str, ...] = ()
    # Dates the text mentions, and the proposed last day it may be sent.
    dates: tuple[date, ...] = ()
    valid_until: date | None = None
    # Whether it asks the reader to book or schedule a call.
    mentions_scheduling: bool = False


_MARKER = re.compile(
    r"^\s*(?:e-?mail|message|touch|follow[- ]?up|step|letter)\s*(?:#|no\.?|number)?\s*(\d{1,2})\b",
    re.IGNORECASE,
)
# A dash, an en dash or an em dash.
_DASHES = "-\u2013\u2014"
_SUBJECT = re.compile(r"^\s*subject(?:\s+line)?\s*[:" + _DASHES + r"]\s*(.*\S)\s*$", re.IGNORECASE)
_SIGN_OFF = re.compile(
    r"^\s*(?:sincerely|best(?: regards| wishes)?|kind regards|warm regards|regards|warmly|"
    r"thanks(?: again| so much)?|thank you|cheers|respectfully|all the best|yours truly|"
    r"with gratitude)\s*[,.!]?\s*(?:\n|$)",
    re.IGNORECASE,
)
_PLACEHOLDER = re.compile(
    r"\[\s*([A-Za-z][A-Za-z .'/_-]{0,40}?)\s*\]|"
    r"\{\{\s*([A-Za-z][A-Za-z .'/_-]{0,40}?)\s*\}\}|"
    r"\{\s*([A-Za-z][A-Za-z .'/_-]{0,40}?)\s*\}|"
    r"<<\s*([A-Za-z][A-Za-z .'/_-]{0,40}?)\s*>>"
)
# What a placeholder's words mean, as one of Sam's merge fields.
_PLACEHOLDER_FIELDS: dict[str, str] = {
    "first name": "firstName",
    "firstname": "firstName",
    "first": "firstName",
    "name": "firstName",
    "contact first name": "firstName",
    "recipient first name": "firstName",
    "last name": "lastName",
    "lastname": "lastName",
    "surname": "lastName",
    "company": "company",
    "company name": "company",
    "organization": "company",
    "organisation": "company",
    "organization name": "company",
    "hospital": "company",
    "hospital name": "company",
    "health system": "company",
    "practice": "company",
    "practice name": "company",
    "account": "company",
    "title": "title",
    "job title": "title",
    "role": "title",
    "city": "city",
    "industry": "industry",
    "your name": "senderName",
    "sender name": "senderName",
    "my name": "senderName",
    "booking link": "bookingLink",
    "calendar link": "bookingLink",
    "scheduling link": "bookingLink",
    "link": "bookingLink",
}
_SCHEDULING = re.compile(
    r"\bbook (?:a|some) (?:time|call|meeting)\b|\bschedul\w* (?:a|some|time)\b|"
    r"\bcalendly\b|\bcalendar link\b|\bpick a time\b|"
    r"\b\d{2}-minute (?:call|conversation|meeting)\b|"
    r"\bfind a time\b|\bset up a (?:call|time|meeting)\b",
    re.IGNORECASE,
)

_MONTHS = {
    name: number
    for number, names in enumerate(
        (
            ("january", "jan"),
            ("february", "feb"),
            ("march", "mar"),
            ("april", "apr"),
            ("may",),
            ("june", "jun"),
            ("july", "jul"),
            ("august", "aug"),
            ("september", "sep", "sept"),
            ("october", "oct"),
            ("november", "nov"),
            ("december", "dec"),
        ),
        start=1,
    )
    for name in names
}
_MONTH = (
    r"(january|february|march|april|may|june|july|august|september|october|november|"
    r"december|jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)\.?"
)
_DATE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(_MONTH + r"\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", re.IGNORECASE),
    re.compile(r"(\d{1,2})(?:st|nd|rd|th)?\s+" + _MONTH + r",?\s+(\d{4})", re.IGNORECASE),
    re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"),
    re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b"),
)


def find_dates(text: str) -> tuple[date, ...]:
    """Every full date the text mentions, in order of appearance, without repeats."""
    found: list[tuple[int, date]] = []
    for index, pattern in enumerate(_DATE_PATTERNS):
        for match in pattern.finditer(text):
            try:
                if index == 0:
                    month, day, year = (
                        _MONTHS[match.group(1).lower()],
                        match.group(2),
                        match.group(3),
                    )
                    value = date(int(year), month, int(day))
                elif index == 1:
                    day, month, year = (
                        match.group(1),
                        _MONTHS[match.group(2).lower()],
                        match.group(3),
                    )
                    value = date(int(year), month, int(day))
                elif index == 2:
                    value = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
                else:
                    value = date(int(match.group(3)), int(match.group(1)), int(match.group(2)))
            except ValueError, KeyError:
                continue
            found.append((match.start(), value))
    ordered: list[date] = []
    for _, value in sorted(found, key=lambda item: item[0]):
        if value not in ordered:
            ordered.append(value)
    return tuple(ordered)


def placeholders_in(text: str) -> tuple[str, ...]:
    """Placeholders as written, such as "[First Name]", in order, without repeats. Sam's
    own merge fields ({{firstName}}) are not placeholders."""
    found: list[str] = []
    for match in _PLACEHOLDER.finditer(text):
        words = next(group for group in match.groups() if group is not None)
        if match.group(0).startswith("{{") and words.strip() in MERGE_FIELDS:
            continue
        if match.group(0) not in found:
            found.append(match.group(0))
    return tuple(found)


def field_for(placeholder: str) -> str:
    """The merge field a placeholder stands for, or "" when Sam has none."""
    match = _PLACEHOLDER.fullmatch(placeholder.strip())
    if match is None:
        return ""
    words = next(group for group in match.groups() if group is not None)
    key = " ".join(re.sub(r"[_\-./]+", " ", words).lower().split())
    return _PLACEHOLDER_FIELDS.get(key, "")


def with_merge_fields(text: str) -> str:
    """The text with each known placeholder replaced by Sam's merge field. Nothing else
    changes; unknown placeholders stay as written."""

    def swap(match: re.Match[str]) -> str:
        name = field_for(match.group(0))
        return "{{" + name + "}}" if name else match.group(0)

    return _PLACEHOLDER.sub(swap, text)


def _signature(body: str) -> str:
    """The closing lines: from the last sign-off line to the end."""
    lines = body.split("\n")
    for index in range(len(lines) - 1, max(len(lines) - 12, -1), -1):
        rest = "\n".join(lines[index:])
        if _SIGN_OFF.match(rest):
            return rest.strip("\n")
    return ""


def _trim_blank(lines: list[str]) -> list[str]:
    start, end = 0, len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return lines[start:end]


def _email(order: int, heading: str, subject: str, lines: list[str], today: date) -> DraftEmail:
    body = "\n".join(_trim_blank(lines))
    found = placeholders_in(f"{subject}\n{body}")
    dates = find_dates(body)
    del today
    return DraftEmail(
        order=order,
        heading=heading,
        subject=subject,
        body=body,
        signature=_signature(body),
        placeholders=found,
        merged_subject=with_merge_fields(subject),
        merged_body=with_merge_fields(body),
        unknown_placeholders=tuple(item for item in found if not field_for(item)),
        dates=dates,
        # The last date the email talks about: after it, the email is out of date.
        valid_until=max(dates) if dates else None,
        mentions_scheduling=bool(_SCHEDULING.search(body)),
    )


def split_emails(text: str, *, today: date) -> tuple[DraftEmail, ...]:
    """The emails in a document, in order. A new email starts at a heading such as
    "Email 2" or "Follow-up 1", or at a "Subject:" line when the document has no such
    headings. Text before the first email is left out. A document with no subject line and
    no heading is one email with no subject."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    markers = [index for index, line in enumerate(lines) if _MARKER.match(line)]
    subjects = [index for index, line in enumerate(lines) if _SUBJECT.match(line)]
    starts = markers if markers else subjects
    if not starts:
        body = _trim_blank(lines)
        if not body:
            return ()
        return (_email(1, "", "", body, today),)
    found: list[DraftEmail] = []
    for number, start in enumerate(starts):
        end = starts[number + 1] if number + 1 < len(starts) else len(lines)
        block = lines[start:end]
        heading = ""
        if markers:
            heading = block[0].strip()
            block = block[1:]
        subject = ""
        for index, line in enumerate(block):
            matched = _SUBJECT.match(line)
            if matched:
                subject = matched.group(1).strip()
                block = block[:index] + block[index + 1 :]
                break
            if line.strip():
                # The subject must come before the text starts.
                break
        if not subject and not "".join(block).strip():
            continue
        found.append(_email(len(found) + 1, heading, subject, block, today))
        if len(found) >= MAX_EMAILS_PER_DOCUMENT:
            break
    return tuple(found)


# What a file is


_INSTRUCTION = re.compile(
    r"\b(?:per day|a day|each day|days? apart|business days?|follow[- ]?ups?|don'?t|do not|"
    r"please|should|must|make sure|send (?:to|only|from)|start with|campaign|cadence|"
    r"sequence|stop (?:if|when)|hold|skip)\b",
    re.IGNORECASE,
)
_GREETING = re.compile(r"^\s*(?:hi|hello|dear|hey|good (?:morning|afternoon))\b", re.I | re.M)


def identify_text(text: str, *, today: date) -> tuple[MaterialKind, float]:
    """What a text document is, by rules, and how sure the rules are (0 to 1)."""
    stripped = text.strip()
    if not stripped:
        return "company_info", 0.0
    addresses = len(set(EMAIL_IN_TEXT.findall(stripped)))
    lines = [line for line in stripped.splitlines() if line.strip()]
    subjects = sum(1 for line in lines if _SUBJECT.match(line))
    markers = sum(1 for line in lines if _MARKER.match(line))
    greetings = len(_GREETING.findall(stripped))
    sign_offs = sum(1 for line in lines if _SIGN_OFF.match(line))
    if addresses >= 3 and addresses * 2 >= len(lines):
        return "contacts", 0.9
    if subjects >= 1 and (greetings >= 1 or sign_offs >= 1):
        return "emails", 0.95
    if markers >= 1 and greetings >= 1:
        return "emails", 0.85
    instructions = len(_INSTRUCTION.findall(stripped))
    if greetings >= 1 and sign_offs >= 1:
        return "emails", 0.7
    if instructions >= 2 and len(stripped) < 6000:
        return "instructions", 0.75
    if instructions == 1:
        return "instructions", 0.4
    if addresses >= 3:
        return "contacts", 0.5
    return "company_info", 0.5


# Instructions


@dataclass(frozen=True, slots=True)
class Hints:
    """What a client's instructions say about the plan. None: not said."""

    new_per_day: int | None = None
    delay: int | None = None
    delay_unit: str | None = None
    total_per_day: int | None = None


_NEW_PER_DAY = re.compile(
    r"(\d{1,3})\s*(?:new\s+)?(?:contacts?|people|leads?|prospects?|first emails?|new)\s*"
    r"(?:a|per|each)\s*(?:business\s+|working\s+|week)?day",
    re.IGNORECASE,
)
_TOTAL_PER_DAY = re.compile(
    r"(?:no more than|at most|max(?:imum)?(?: of)?|up to)\s*(\d{1,3})\s*emails?\s*"
    r"(?:a|per|each)\s*day",
    re.IGNORECASE,
)
_DELAY = re.compile(
    r"(\d{1,2})\s*(business|working|calendar)?\s*days?\s*(?:apart|between|later|after|gap)",
    re.IGNORECASE,
)


def read_hints(text: str) -> Hints:
    new = _NEW_PER_DAY.search(text)
    total = _TOTAL_PER_DAY.search(text)
    delay = _DELAY.search(text)
    unit = None
    if delay is not None:
        word = (delay.group(2) or "").lower()
        unit = "calendar" if word == "calendar" else "business"
    return Hints(
        new_per_day=int(new.group(1)) if new else None,
        total_per_day=int(total.group(1)) if total else None,
        delay=int(delay.group(1)) if delay else None,
        delay_unit=unit,
    )


# Contacts, group by group

_AUDIENCE_HEADERS = (
    "campaign",
    "campaign name",
    "audience",
    "segment",
    "group",
    "list",
    "list name",
    "category",
    "target",
    "persona",
)
_CERTAINTY_HEADERS = (
    "how sure",
    "how_sure",
    "certainty",
    "confidence",
    "email confidence",
    "email certainty",
    "email status",
    "verification",
    "verified",
    "accuracy",
)
_STATUS_HEADERS = ("status", "state", "load status", "ready", "readiness", "row status")
_BACKUP_WORDS = ("backup", "back-up", "alternate", "alternative", "secondary", "second contact")
_COMPANY_EXTRA = (
    "system",
    "health system",
    "hospital",
    "facility",
    "institution",
    "agency",
    "firm",
    "school",
)
_NOTE_WORDS = ("note", "comment", "remark")
_RECRUITING = re.compile(
    r"\bretired\b|\bconsult\w*\b|\bcandidate\w*\b|\badvis[oe]r\w*\b|\bformer(?:ly)?\b|"
    r"\bindependent\b|\bfreelanc\w*\b|\bopen to work\b|\brecruit\w*\b|\bex-",
    re.IGNORECASE,
)
# Words in a status cell that mean the row is not ready to be emailed.
_NOT_READY = re.compile(
    r"\bnot ready\b|\bno\b|\bneeds?\b|\bhold\b|\bmissing\b|\bcall\b|\bdo not\b|"
    r"\bdon'?t\b|\bskip\b|\bresearch\b|\binvalid\b|\bbad\b|\bpending\b|\bunverified\b",
    re.IGNORECASE,
)


def _key(header: str) -> str:
    return " ".join(re.sub(r"[_\-.:]+", " ", header).strip().lower().split())


@dataclass(frozen=True, slots=True)
class Columns:
    """Which column holds what. -1 when none."""

    email: int = -1
    first_name: int = -1
    last_name: int = -1
    full_name: int = -1
    company: int = -1
    title: int = -1
    phone: int = -1
    website: int = -1
    city: int = -1
    industry: int = -1
    audience: int = -1
    certainty: int = -1
    status: int = -1
    backups: tuple[int, ...] = ()
    notes: tuple[int, ...] = ()


def find_columns(table: Table, *, audience: str = "") -> Columns:
    """Which column holds what, by name first (`guess_mapping`) and then by the words
    clients use for groups, certainty, readiness, backups and notes. `audience` names the
    column to group by when the person chose one."""
    mapping = guess_mapping(table.headers, table.rows)
    keys = [_key(header) for header in table.headers]

    def mapped(name: str) -> int:
        return mapping.index(name) if name in mapping else -1

    company = mapped("company")
    if company < 0:
        company = next((index for index, key in enumerate(keys) if key in _COMPANY_EXTRA), -1)
    chosen = _key(audience)
    group = next((index for index, key in enumerate(keys) if chosen and key == chosen), -1)
    if group < 0 and not chosen:
        group = next((index for index, key in enumerate(keys) if key in _AUDIENCE_HEADERS), -1)
    certainty = next(
        (index for index, key in enumerate(keys) if key in _CERTAINTY_HEADERS or "sure" in key),
        -1,
    )
    status = next((index for index, key in enumerate(keys) if key in _STATUS_HEADERS), -1)
    backups = tuple(
        index for index, key in enumerate(keys) if any(word in key for word in _BACKUP_WORDS)
    )
    notes_column = mapped("notes")
    notes = tuple(
        index
        for index, key in enumerate(keys)
        if index == notes_column
        or (any(word in key for word in _NOTE_WORDS) and index not in backups)
    )
    taken = {group, certainty, status, *backups}
    return Columns(
        email=mapped("email") if mapped("email") not in taken else -1,
        first_name=mapped("first_name"),
        last_name=mapped("last_name"),
        full_name=mapped("full_name") if mapped("full_name") not in taken else -1,
        company=company if company not in taken else -1,
        title=mapped("title"),
        phone=mapped("phone"),
        website=mapped("website"),
        city=mapped("city"),
        industry=mapped("industry"),
        audience=group,
        certainty=certainty,
        status=status,
        backups=backups,
        notes=notes,
    )


@dataclass(frozen=True, slots=True)
class Person:
    """One person read from a contacts file. A backup is a separate person linked to the
    row it came from."""

    row: int
    email: str
    first_name: str
    last_name: str
    company: str = ""
    title: str = ""
    phone: str = ""
    website: str = ""
    city: str = ""
    industry: str = ""
    notes: str = ""
    # The source's own words about how sure the address is, and what they mean.
    how_sure: str = ""
    certainty: str = ""
    file_ready: bool = True
    file_status: str = ""
    audience: str = ""
    is_backup: bool = False
    # The row number of the person this one backs up.
    backup_of: int | None = None


@dataclass(frozen=True, slots=True)
class Group:
    """The people of one audience, and what reading them showed."""

    name: str
    people: tuple[Person, ...]
    backups: tuple[Person, ...]
    # Sentences about how a column reads in this group, e.g. that the backup column
    # holds notes here.
    warnings: tuple[str, ...] = ()
    # Why it looks like recruiting or advisory outreach rather than sales, or "".
    recruiting: str = ""


def _cell(row: tuple[str, ...], index: int) -> str:
    return row[index].strip() if 0 <= index < len(row) else ""


def _split_name(full: str) -> tuple[str, str]:
    words = [word for word in re.split(r"\s+", full.strip()) if word]
    # Drop titles and letters after the name ("Dr.", "MD", "Jr.").
    words = [
        word
        for word in words
        if word.rstrip(".,").lower() not in {"dr", "mr", "mrs", "ms", "md", "jr", "sr", "phd"}
    ]
    if not words:
        return "", ""
    if len(words) == 1:
        return words[0].strip(","), ""
    return words[0].strip(","), words[-1].strip(",")


def _backup_person(text: str, *, row: int, company: str) -> Person | None:
    """A backup cell holding a person: a name and an address. None when the cell holds
    something else (a note or a link)."""
    found = EMAIL_IN_TEXT.search(text)
    if found is None:
        return None
    before = text[: found.start()]
    named = re.split(r"[,;(<\[|:\n]", before)[0].strip(" " + _DASHES)
    first, last = _split_name(named) if re.search(r"[A-Za-z]", named) else ("", "")
    title = ""
    parts = [part.strip() for part in re.split(r"[,;(\n]", before) if part.strip()]
    if len(parts) > 1:
        title = parts[1].strip(" )" + _DASHES)[:120]
    return Person(
        row=row,
        email=found.group(0).lower(),
        first_name=first[:80],
        last_name=last[:80],
        company=company,
        title=title,
        is_backup=True,
        backup_of=row,
    )


def _ready(status: str) -> bool:
    return not _NOT_READY.search(status)


def read_groups(table: Table, columns: Columns, *, first_line: int = 2) -> tuple[Group, ...]:
    """The people of each group, in file order. Without a group column every row is one
    group named after nothing (""). Values are checked per group, because a column can
    mean different things in different groups."""
    by_group: dict[str, list[tuple[int, tuple[str, ...]]]] = {}
    for number, row in enumerate(table.rows, start=first_line):
        name = _cell(row, columns.audience) if columns.audience >= 0 else ""
        by_group.setdefault(name, []).append((number, row))
    groups: list[Group] = []
    for name, rows in by_group.items():
        people: list[Person] = []
        backups: list[Person] = []
        warnings: list[str] = []
        backup_cells = 0
        backup_people = 0
        for number, row in rows:
            email_cell = _cell(row, columns.email)
            match = EMAIL_IN_TEXT.search(email_cell) if email_cell else None
            first, last = _cell(row, columns.first_name), _cell(row, columns.last_name)
            if not first and not last and columns.full_name >= 0:
                first, last = _split_name(_cell(row, columns.full_name))
            company = _cell(row, columns.company)
            notes = [_cell(row, index) for index in columns.notes if _cell(row, index)]
            for index in columns.backups:
                cell = _cell(row, index)
                if not cell:
                    continue
                backup_cells += 1
                person = _backup_person(cell, row=number, company=company)
                if person is None:
                    # Here the backup column holds a note or a link, not a person.
                    notes.append(cell)
                    continue
                backup_people += 1
                backups.append(person)
            how_sure = _cell(row, columns.certainty)
            status = _cell(row, columns.status)
            people.append(
                Person(
                    row=number,
                    email=match.group(0).lower() if match else "",
                    first_name=first[:80],
                    last_name=last[:80],
                    company=company[:160],
                    title=_cell(row, columns.title)[:120],
                    phone=_cell(row, columns.phone)[:40],
                    website=_cell(row, columns.website)[:200],
                    city=_cell(row, columns.city)[:80],
                    industry=_cell(row, columns.industry)[:80],
                    notes=" ".join(" ".join(notes).split())[:500],
                    how_sure=how_sure,
                    certainty=collapse_certainty(how_sure) or "",
                    file_ready=_ready(status),
                    file_status=status[:120],
                    audience=name,
                )
            )
        if backup_cells and backup_people * 2 < backup_cells and columns.backups:
            label = table.headers[columns.backups[0]]
            warnings.append(
                f'In "{name or "this list"}" the {label!r} column holds notes or links, not '
                "people, so it was read as notes."
            )
        warnings.extend(_repeats(table, columns, name, [row for _, row in rows]))
        titles = " ".join(person.title + " " + person.notes for person in people)
        recruiting = ""
        hits = sum(1 for person in people if _RECRUITING.search(f"{person.title} {person.notes}"))
        if _RECRUITING.search(name) or (people and hits * 3 >= len(people) and hits >= 1):
            sample = _RECRUITING.search(f"{name} {titles}")
            word = sample.group(0).lower() if sample else "candidate"
            recruiting = (
                f"This group looks like recruiting or advisory outreach (titles and notes "
                f'such as "{word}"), not sales.'
            )
        groups.append(
            Group(
                name=name,
                people=tuple(people),
                backups=tuple(backups),
                warnings=tuple(warnings),
                recruiting=recruiting,
            )
        )
    return tuple(groups)


def _repeats(table: Table, columns: Columns, name: str, rows: list[tuple[str, ...]]) -> list[str]:
    """Columns that, in this group, only repeat another column (e.g. "system" repeating
    the title)."""
    found: list[str] = []
    watched = [index for index in (columns.company, columns.title, columns.full_name) if index >= 0]
    seen: set[frozenset[int]] = set()
    for index in range(len(table.headers)):
        for other in watched:
            if index == other or frozenset((index, other)) in seen:
                continue
            seen.add(frozenset((index, other)))
            pairs = [
                (_cell(row, index), _cell(row, other))
                for row in rows
                if _cell(row, index) and _cell(row, other)
            ]
            if (
                len(pairs) >= 2
                and sum(a.lower() == b.lower() for a, b in pairs) * 5 >= len(pairs) * 4
            ):
                found.append(
                    f'In "{name or "this list"}" the {table.headers[index]!r} column repeats '
                    f"{table.headers[other]!r}."
                )
    return found


# Matching documents to groups

_STOP = frozenset(
    {
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "for",
        "to",
        "that",
        "their",
        "your",
        "our",
        "with",
        "in",
        "on",
        "by",
        "is",
        "are",
        "email",
        "emails",
        "docx",
        "pdf",
        "txt",
        "doc",
        "copy",
        "final",
        "draft",
        "v1",
        "v2",
        "new",
    }
)


def words_of(text: str) -> frozenset[str]:
    words: set[str] = set()
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        if word in _STOP or len(word) < 2:
            continue
        words.add(word[:-1] if len(word) > 3 and word.endswith("s") else word)
    return frozenset(words)


def likeness(first: str, second: str) -> float:
    """How alike two names are, 0 to 1, by the words they share."""
    a, b = words_of(first), words_of(second)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


@dataclass(frozen=True, slots=True)
class DocumentEmails:
    name: str
    emails: tuple[DraftEmail, ...]


@dataclass(frozen=True, slots=True)
class Match:
    group: str
    document: str
    score: float


def match_documents(groups: list[str], documents: list[DocumentEmails]) -> tuple[Match, ...]:
    """Which document of emails is for which group: the most alike pairs first, each
    document and group used once. A document with nothing in common with any group is
    left unmatched (Sam asks)."""
    scored: list[Match] = []
    for document in documents:
        text = " ".join(
            [document.name, *(f"{item.heading} {item.subject}" for item in document.emails)]
        )
        for group in groups:
            score = likeness(document.name, group) * 2 + likeness(text, group)
            if score > 0:
                scored.append(Match(group=group, document=document.name, score=score))
    if len(groups) == 1 and len(documents) == 1 and not scored:
        return (Match(group=groups[0], document=documents[0].name, score=0.0),)
    chosen: list[Match] = []
    used_groups: set[str] = set()
    used_documents: set[str] = set()
    for match in sorted(scored, key=lambda item: -item.score):
        if match.group in used_groups or match.document in used_documents:
            continue
        chosen.append(match)
        used_groups.add(match.group)
        used_documents.add(match.document)
    return tuple(chosen)


@dataclass(frozen=True, slots=True)
class Question:
    key: str
    text: str
    # A suggested answer, shown filled in.
    suggestion: str = ""


@dataclass(frozen=True, slots=True)
class Materials:
    """Everything read from one hand-over, before a plan is made."""

    groups: tuple[Group, ...] = ()
    documents: tuple[DocumentEmails, ...] = ()
    instructions: str = ""
    company_info: str = ""
    hints: Hints = field(default_factory=Hints)
    # One line per file: its name and what it was read as.
    files: tuple[tuple[str, str], ...] = ()
    problems: tuple[str, ...] = ()
    # The header of the column the groups come from, such as "campaign".
    group_column: str = ""
