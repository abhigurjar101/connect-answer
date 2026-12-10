"""ICD-10-CM diagnosis codes, the shared lookup every module's screens search.

CMS publishes the ICD-10-CM code set every year as a zip with an "order" file
(`icd10cm_order_2027.txt`): one code a line, fixed width (an order number, the code
without its dot, a flag for a code that can be billed, a short and a long description).
The load (`infrastructure/icd_file.py`) keeps every code of the file; the lookup searches
by code or words. Until a file is loaded, a short starting list of codes a medical supplier
uses often (`STARTER`) answers the lookup, so the search is never empty. The descriptions
are CMS's public-domain wording; no patient data.

A code is written with its dot (`G47.33`). Codes are compared without the dot and in upper
case, so `g4733` finds `G47.33`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_DESCRIPTION = 400
MAX_RESULTS = 50

_BARE = re.compile(r"^[A-Z][0-9][0-9A-Z]{1,5}$")


@dataclass(frozen=True, slots=True)
class IcdCode:
    code: str
    """With its dot, such as `G47.33`."""
    description: str
    billable: bool = True
    """False for a category heading that is not specific enough to bill."""


def bare(code: str) -> str:
    """The code without its dot or spaces, in upper case: how codes are compared."""
    return "".join(code.split()).replace(".", "").upper()


def dotted(code: str) -> str:
    """The code as it is written: a dot after the third character when it is longer."""
    plain = bare(code)
    return f"{plain[:3]}.{plain[3:]}" if len(plain) > 3 else plain


def is_code(text: str) -> bool:
    return bool(_BARE.match(bare(text)))


def matches(allowed: str, code: str) -> bool:
    """A code is allowed by an entry that is the same code or a category above it (`G47.3`
    allows `G47.33`)."""
    return bare(code).startswith(bare(allowed))


def off_list(codes: tuple[str, ...] | list[str], allowed: frozenset[str]) -> tuple[str, ...]:
    """The codes no entry of the allowed list covers. An empty list allows every code."""
    if not allowed:
        return ()
    return tuple(code for code in codes if not any(matches(a, code) for a in allowed))


STARTER: tuple[IcdCode, ...] = (
    IcdCode("G47.30", "Sleep apnea, unspecified"),
    IcdCode("G47.31", "Primary central sleep apnea"),
    IcdCode("G47.33", "Obstructive sleep apnea (adult) (pediatric)"),
    IcdCode("G47.39", "Other sleep apnea"),
    IcdCode("J44.9", "Chronic obstructive pulmonary disease, unspecified"),
    IcdCode("J44.1", "Chronic obstructive pulmonary disease with (acute) exacerbation"),
    IcdCode("J43.9", "Emphysema, unspecified"),
    IcdCode("J84.10", "Pulmonary fibrosis, unspecified"),
    IcdCode(
        "J96.10",
        "Chronic respiratory failure, unspecified whether with hypoxia or hypercapnia",
    ),
    IcdCode("J96.11", "Chronic respiratory failure with hypoxia"),
    IcdCode("J96.12", "Chronic respiratory failure with hypercapnia"),
    IcdCode("R09.02", "Hypoxemia"),
    IcdCode("E66.2", "Morbid (severe) obesity with alveolar hypoventilation"),
    IcdCode("I50.9", "Heart failure, unspecified"),
    IcdCode("E11.9", "Type 2 diabetes mellitus without complications"),
    IcdCode("E11.65", "Type 2 diabetes mellitus with hyperglycemia"),
    IcdCode("E10.9", "Type 1 diabetes mellitus without complications"),
    IcdCode("M17.11", "Unilateral primary osteoarthritis, right knee"),
    IcdCode("M17.12", "Unilateral primary osteoarthritis, left knee"),
    IcdCode("R26.89", "Other abnormalities of gait and mobility"),
    IcdCode("R26.2", "Difficulty in walking, not elsewhere classified"),
    IcdCode("Z74.09", "Other reduced mobility"),
    IcdCode("Z99.81", "Dependence on supplemental oxygen"),
    IcdCode("Z99.89", "Dependence on other enabling machines and devices"),
    IcdCode("L89.90", "Pressure ulcer of unspecified site, unspecified stage"),
    IcdCode("G35", "Multiple sclerosis"),
    IcdCode("G12.21", "Amyotrophic lateral sclerosis"),
    IcdCode("G80.9", "Cerebral palsy, unspecified"),
    IcdCode(
        "I69.351",
        "Hemiplegia and hemiparesis following cerebral infarction affecting right dominant side",
    ),
    IcdCode("N39.0", "Urinary tract infection, site not specified"),
)
"""A starting list for the lookup before CMS's file is loaded: common codes for sleep,
breathing, mobility and diabetes supplies. Checked by a person against the current file
when one is loaded; the file replaces it."""


def search_starter(query: str, limit: int = MAX_RESULTS) -> list[IcdCode]:
    """The starting list's codes that fit the query, by code first, then by words."""
    return search(STARTER, query, limit)


def search(codes: tuple[IcdCode, ...] | list[IcdCode], query: str, limit: int) -> list[IcdCode]:
    text = " ".join(query.split()).lower()
    if not text:
        return list(codes[:limit])
    key = bare(text)
    by_code = [c for c in codes if bare(c.code).startswith(key)]
    words = text.split()
    by_words = [
        c
        for c in codes
        if c not in by_code and all(word in c.description.lower() for word in words)
    ]
    return (by_code + by_words)[:limit]
