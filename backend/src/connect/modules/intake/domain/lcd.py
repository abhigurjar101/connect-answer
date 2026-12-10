"""Medicare's coverage policies (LCDs) as a reference, and how a base rule set cites one.

A Local Coverage Determination (LCD) is the Medicare contractor's written policy for a kind
of equipment: who qualifies and what the records must show. Connect Answer keeps a copy of
the current ones (`Lcd`), loaded from CMS's Medicare Coverage Database download, so a
person writing or approving a base rule set can read the policy beside it.

A base rule set cites the LCD it was written from (`LcdCitation`): its id and, when known,
the version. When a load finds a newer version than an approved rule set cites, that rule
set is "Medicare changed: review" (`review_reason`). Nothing changes an approved rule set:
a person reads the new policy and approves a new version that cites it, and the flag
clears. The flag is worked out each time from the two, never stored.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

from connect.platform.common.errors import ValidationError

MAX_TITLE = 300
MAX_TEXT = 400_000
"""Characters of an LCD's coverage text kept. A longer text is cut, and says so."""
MAX_CODES = 400

_LCD_ID = re.compile(r"^L?(\d{4,6})$")

DMEPOS_PREFIXES: tuple[str, ...] = ("A", "B", "E", "K", "L")
"""HCPCS code letters for equipment and supplies. An LCD naming one of these is kept by the
loader; others (drugs, procedures) are left out unless a rule set cites them."""

CHANGED = "Medicare changed: review"


def clean_lcd_id(value: object) -> str:
    """An LCD id as CMS shows it: L and digits (L33718). Empty when given empty."""
    text = "".join(str(value or "").split()).upper()
    if not text:
        return ""
    found = _LCD_ID.match(text)
    if found is None:
        raise ValidationError(f"{text} is not an LCD id, such as L33718")
    return f"L{found.group(1)}"


def _version(value: object) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValidationError("an LCD version is a whole number")
    try:
        number = int(str(value).strip())
    except ValueError:
        raise ValidationError("an LCD version is a whole number") from None
    if not 1 <= number <= 100_000:
        raise ValidationError("an LCD version is a whole number from 1")
    return number


@dataclass(frozen=True, slots=True)
class LcdCitation:
    """The LCD a base rule set was written from."""

    id: str
    version: int | None = None
    """The LCD version it was written from. None: not recorded (never guessed)."""
    title: str = ""


def citation_of(raw: object) -> LcdCitation | None:
    """The citation in a rule set's body, cleaned. None when there is none."""
    if raw is None or raw == {}:
        return None
    if not isinstance(raw, dict):
        raise ValidationError("an LCD citation has an id, a version and a title")
    item = cast(dict[str, Any], raw)
    lcd_id = clean_lcd_id(item.get("id"))
    if not lcd_id:
        return None
    title = " ".join(str(item.get("title") or "").split())[:MAX_TITLE]
    return LcdCitation(lcd_id, _version(item.get("version")), title)


def citation_body(citation: LcdCitation) -> dict[str, Any]:
    return {"id": citation.id, "version": citation.version, "title": citation.title}


@dataclass(frozen=True, slots=True)
class Lcd:
    """One LCD as the reference holds it: the newest version a load found."""

    lcd_id: str
    title: str
    version: int | None
    effective: str
    """ISO date the version took effect. Empty when the file did not say."""
    contractors: tuple[str, ...] = ()
    """The contractors (and jurisdictions) that publish it, as the file names them."""
    hcpcs: tuple[str, ...] = ()
    text: str = ""
    """The coverage indications and documentation requirements, as plain text."""
    source: str = ""
    """What it was loaded from (the file's name)."""
    loaded_at: datetime | None = None

    def covers_equipment(self) -> bool:
        return any(code.startswith(DMEPOS_PREFIXES) for code in self.hcpcs)


def clean_codes(values: object) -> tuple[str, ...]:
    """HCPCS codes in capitals, each once, in the order given."""
    if values is None:
        return ()
    if not isinstance(values, list | tuple):
        raise ValidationError("the codes are a list, such as E0601")
    found: list[str] = []
    for value in cast(list[Any], values):
        code = re.sub(r"[^A-Z0-9]", "", str(value).upper())
        if not code:
            continue
        if len(code) > 10:
            raise ValidationError(f"{code} is not a HCPCS code")
        if code not in found:
            found.append(code)
    if len(found) > MAX_CODES:
        raise ValidationError(f"at most {MAX_CODES} codes")
    return tuple(found)


def clean_lcd(lcd: Lcd) -> Lcd:
    """An LCD as it is kept: the id cleaned, the codes cleaned, the text cut to size."""
    text = lcd.text.strip()
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + "\n[The text was cut here: read the full LCD on cms.gov.]"
    return Lcd(
        lcd_id=clean_lcd_id(lcd.lcd_id),
        title=" ".join(lcd.title.split())[:MAX_TITLE],
        version=lcd.version,
        effective=lcd.effective.strip()[:10],
        contractors=tuple(dict.fromkeys(c.strip() for c in lcd.contractors if c.strip())),
        hcpcs=clean_codes(list(lcd.hcpcs)),
        text=text,
        source=lcd.source.strip()[:300],
        loaded_at=lcd.loaded_at,
    )


def newest(lcds: list[Lcd]) -> dict[str, Lcd]:
    """Per LCD id, the version with the highest number (a version not numbered counts
    lowest)."""
    found: dict[str, Lcd] = {}
    for lcd in lcds:
        before = found.get(lcd.lcd_id)
        if before is None or (lcd.version or 0) > (before.version or 0):
            found[lcd.lcd_id] = lcd
    return found


def is_newer(reference: Lcd | None, citation: LcdCitation | None) -> bool:
    """Whether the reference holds a newer version than the rule set cites. A citation with
    no version is out of date as soon as the reference knows one."""
    if reference is None or citation is None or reference.version is None:
        return False
    return citation.version is None or reference.version > citation.version


def review_reason(reference: Lcd | None, citation: LcdCitation | None) -> str:
    """Why an approved base rule set needs a person: empty when it does not."""
    if not is_newer(reference, citation) or reference is None or citation is None:
        return ""
    cited = f"version {citation.version}" if citation.version is not None else "no version"
    return (
        f"{CHANGED}. The rules cite {citation.id} {cited}; Medicare's current version is "
        f"{reference.version}. Read the LCD, then approve a new version that cites it."
    )


def lcd_codes(references: Mapping[str, Lcd], lcd_id: str) -> tuple[str, ...]:
    found = references.get(lcd_id)
    return found.hcpcs if found is not None else ()
