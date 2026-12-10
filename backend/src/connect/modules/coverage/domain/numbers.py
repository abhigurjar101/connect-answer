"""Whether a policy's member id has the shape its payer gives member ids.

A Medicare payer's member id is the Medicare Beneficiary Identifier (MBI), in the format
CMS publishes: 11 characters, ignoring dashes and spaces, in the pattern

    position  1   2   3   4   5   6   7   8   9   10  11
              C   A   AN  N   A   AN  N   A   A   N   N

where C is a digit 1 to 9, N a digit 0 to 9, A a letter and AN a letter or digit, and the
letters S, L, O, I, B and Z are never used. The old Health Insurance Claim Number (9 digits
and a letter, or the Railroad Board's letters and digits) is refused with its own words, as
the existing product warned: the person asks for the new card.

Any other payer's member id is checked against the formats a person listed on the payer
(`Payer.member_id_formats`); with none listed it is only checked for letters, digits,
dashes and spaces. A problem is said in plain words and never repeats the member id.
"""

from __future__ import annotations

import re

from connect.modules.coverage.domain.payers import Payer

_LETTER = "AC-HJKMNP-RT-Y"
MBI = re.compile(
    rf"^[1-9][{_LETTER}][{_LETTER}0-9][0-9][{_LETTER}][{_LETTER}0-9][0-9][{_LETTER}]{{2}}[0-9]{{2}}$"
)
_HICN = re.compile(r"^(?:[0-9]{9}[A-Z][A-Z0-9]?|[A-Z]{1,3}[0-9]{6}(?:[0-9]{3})?)$")
_SHAPE = re.compile(r"^[A-Za-z0-9\- ]+$")
_SEPARATORS = re.compile(r"[\s-]")

MBI_EXAMPLE = "1EG4-TE5-MK73"
"""The example MBI CMS publishes."""


def mbi_problem(member_id: str) -> str:
    """Why a Medicare member id is not an MBI, or empty when it is one."""
    text = _SEPARATORS.sub("", member_id.upper())
    if MBI.match(text):
        return ""
    if _HICN.match(text):
        return (
            "this looks like an old Medicare number (HICN); Medicare uses the 11-character "
            "Medicare Beneficiary Identifier (MBI) now. Ask the patient for the new card"
        )
    if len(text) != 11:
        return f"a Medicare number (MBI) has 11 letters and digits, like {MBI_EXAMPLE}"
    return (
        "this is not a Medicare number (MBI): it starts with a digit 1 to 9, has digits in "
        "places 4, 7, 10 and 11, letters in places 2, 5, 8 and 9, and never the letters "
        f"S, L, O, I, B or Z (like {MBI_EXAMPLE})"
    )


def fits(member_id: str, mask: str) -> bool:
    """Whether a member id has a mask's shape: `#` a digit, `@` a letter, `?` either, `*`
    anything after, any other character itself. Case and spaces around are ignored."""
    text = member_id.strip().upper()
    for index, want in enumerate(mask.upper()):
        if want == "*":
            return True
        if index >= len(text):
            return False
        have = text[index]
        if want == "#":
            ok = have.isdigit()
        elif want == "@":
            ok = have.isalpha()
        elif want == "?":
            ok = have.isalnum()
        else:
            ok = have == want
        if not ok:
            return False
    return len(text) == len(mask)


def member_id_problems(member_id: str, payer: Payer | None) -> tuple[str, ...]:
    """What is wrong with a member id for its payer. Empty: nothing."""
    text = member_id.strip()
    if not text:
        return ()
    if not _SHAPE.match(text):
        return ("a member id has only letters, digits, dashes and spaces",)
    if payer is None:
        return ()
    if payer.medicare:
        problem = mbi_problem(text)
        return (problem,) if problem else ()
    if payer.member_id_formats and not any(fits(text, mask) for mask in payer.member_id_formats):
        shapes = ", ".join(payer.member_id_formats)
        return (f"a member id of {payer.name} looks like {shapes} (# a digit, @ a letter)",)
    return ()
