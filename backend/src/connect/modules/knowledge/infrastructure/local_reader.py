"""A policy reader that uses no AI: for a developer's machine and tests, where no model is
set up. It picks the policy's sentences that state a requirement ("must", "required",
"is covered when", a number with "at least") and proposes each as a check to review, quoting
the sentence itself. Every check it proposes has severity `review`: a person decides.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

_SENTENCE = re.compile(r"(?<=[.;:])\s+(?=[A-Z0-9(])")
_CUE = re.compile(
    r"\b(must|required|requires|shall|is covered (?:if|when)|are covered (?:if|when)|"
    r"documentation (?:of|must)|at least|no more than|within \d+)\b",
    re.IGNORECASE,
)
_AT_LEAST = re.compile(
    r"(?:at least|greater than or equal to|>=|no less than)\s+(\d+(?:\.\d+)?)", re.IGNORECASE
)
_AT_MOST = re.compile(
    r"(?:no more than|at most|less than or equal to|<=)\s+(\d+(?:\.\d+)?)", re.IGNORECASE
)
_WORD = re.compile(r"[a-z]+")
_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "were",
        "will",
        "with",
        "must",
        "shall",
        "required",
        "requires",
        "covered",
        "if",
        "when",
        "least",
        "no",
        "more",
        "than",
        "within",
        "which",
        "who",
        "whose",
        "any",
        "all",
        "each",
        "been",
        "being",
        "beneficiary",
        "patient",
    ]
)
MAX_CHECKS = 25


def _fact(sentence: str) -> str:
    words = [w for w in _WORD.findall(sentence.lower()) if w not in _STOP and len(w) > 2]
    return "_".join(words[:4])[:60] or "requirement"


class LocalPolicyReader:
    kind = "local"

    async def read(self, title: str, text: str) -> list[Mapping[str, Any]]:
        found: list[Mapping[str, Any]] = []
        seen: set[str] = set()
        for raw in _SENTENCE.split(" ".join(text.split())):
            sentence = raw.strip()
            if len(sentence) < 20 or len(sentence) > 600 or not _CUE.search(sentence):
                continue
            fact = _fact(sentence)
            if fact in seen:
                continue
            seen.add(fact)
            entry: dict[str, Any] = {
                "key": f"r{len(found) + 1}",
                "label": sentence[:280],
                "fact": fact if fact[0].isalpha() else f"f_{fact}",
                "operator": "yes",
                "quote": sentence,
                "severity": "review",
            }
            low, high = _AT_LEAST.search(sentence), _AT_MOST.search(sentence)
            if low:
                entry.update(operator="at_least", value=float(low.group(1)))
            elif high:
                entry.update(operator="at_most", value=float(high.group(1)))
            found.append(entry)
            if len(found) >= MAX_CHECKS:
                break
        return found
