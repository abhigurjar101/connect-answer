"""Reading a policy for routing rows and check sentences without an AI model (wave 3).

`routing_rows` finds the sentences that say where claims go (electronically through a
clearinghouse, the payer's portal, on paper, on a special invoice) and proposes one row for
each, quoting the sentence. `check_sentences` lists the sentences that state a requirement
(must, required, within, at least), for a custom check writer to turn into blocks. Both are
only proposals: the assistant keeps an entry only when its quote is in the text, and a person
approves in `rules`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

MAX_ROWS = 10
MAX_SENTENCES = 10

_SENTENCE = re.compile(r"(?<=[.;!?])\s+")
_CLAIMS = re.compile(r"\b(claims?|bill(?:ed|ing)?|submi(?:t|tted|ssion))\b", re.IGNORECASE)
_ROUTES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("portal", re.compile(r"\b(portal|web ?site|online)\b", re.IGNORECASE)),
    ("paper_hcfa", re.compile(r"\b(paper|cms[- ]?1500|hcfa|mail(?:ed)?)\b", re.IGNORECASE)),
    ("specialized_invoice", re.compile(r"\binvoice\b", re.IGNORECASE)),
    (
        "clearinghouse",
        re.compile(r"\b(electronic(?:ally)?|clearinghouse|837p?|edi)\b", re.IGNORECASE),
    ),
)
_REFUSED = re.compile(r"\b(not|never|no longer|returned|rejected|denied|unpaid)\b", re.IGNORECASE)
"""A sentence that says a way is refused is not a route."""
_CUE = re.compile(r"\b(must|required|requires|within|at least|no later than)\b", re.IGNORECASE)


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE.split(" ".join(text.split())) if s.strip()]


def routing_rows(text: str, payer_id: str) -> list[Mapping[str, Any]]:
    found: list[Mapping[str, Any]] = []
    seen: set[str] = set()
    for sentence in _sentences(text):
        if len(sentence) < 20 or len(sentence) > 600 or not _CLAIMS.search(sentence):
            continue
        if _REFUSED.search(sentence):
            continue
        route = next((name for name, pattern in _ROUTES if pattern.search(sentence)), "")
        if not route or route in seen:
            continue
        seen.add(route)
        row: dict[str, Any] = {"route": route, "status": "active", "quote": sentence}
        if payer_id:
            row["payer_id"] = payer_id
        found.append(row)
        if len(found) >= MAX_ROWS:
            break
    return found


def check_sentences(text: str) -> list[str]:
    found: list[str] = []
    for sentence in _sentences(text):
        if 20 <= len(sentence) <= 600 and _CUE.search(sentence) and sentence not in found:
            found.append(sentence)
        if len(found) >= MAX_SENTENCES:
            break
    return found
