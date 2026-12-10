"""A writer of custom checks from words that runs without an AI model, for local work and
tests: it recognises a few plain sentence shapes ("X within N days of Y", "X is filled
in", "at least N documents of a kind") over the field labels. Anything else is proposed
as the closest "field is filled in" block, for a person to correct. Its answer is only a
proposal, cleaned and kept as a draft like the model's."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

_DAYS = re.compile(r"within\s+(\d{1,4})\s+days?", re.IGNORECASE)
_AT_LEAST = re.compile(r"at\s+least\s+(\d{1,3})", re.IGNORECASE)
_WORD = re.compile(r"[a-z0-9]+")


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


def _best(text: str, fields: Mapping[str, tuple[str, str]], kind: str, skip: str = "") -> str:
    said = _words(text)
    ranked = sorted(
        (
            (len(said & _words(label + " " + name.replace(".", " ").replace("_", " "))), name)
            for name, (field_kind, label) in fields.items()
            if field_kind == kind and name != skip and not name.startswith("documents.")
        ),
        reverse=True,
    )
    return ranked[0][1] if ranked and ranked[0][0] > 0 else ""


def _key(text: str) -> str:
    words = [w for w in _WORD.findall(text.lower()) if len(w) > 2][:5]
    key = "_".join(words) or "custom_check"
    return ("w_" + key)[:60] if not key[0].isalpha() else key[:60]


class LocalCheckWriter:
    kind = "local"

    async def write(self, words: str, fields: Mapping[str, tuple[str, str]]) -> Mapping[str, Any]:
        body: dict[str, Any] = {
            "key": _key(words),
            "label": words[:200],
            "stage": 3,
            "severity": "warning",
        }
        days = _DAYS.search(words)
        if days:
            left = _best(words, fields, "date")
            right = _best(words, fields, "date", skip=left) or "order.order_date"
            if left and right and left != right:
                body["block"] = {
                    "type": "date_compare",
                    "left": left,
                    "op": "within_days",
                    "right": right,
                    "days": int(days.group(1)),
                }
                return body
        least = _AT_LEAST.search(words)
        if least and "document" in words.lower():
            body["block"] = {
                "type": "count",
                "of": "documents",
                "codes": [],
                "compare": "at_least",
                "value": int(least.group(1)),
            }
            return body
        field = _best(words, fields, "text") or _best(words, fields, "date") or "order.order_date"
        body["block"] = {"type": "field_present", "field": field, "present": True}
        return body
