"""Product-to-diagnosis mapping drafted from Medicare policy articles (wave 3, master prompt v4 7).

CMS's billing and coding articles beside the LCDs name, per item code, the ICD-10 codes that
support medical necessity. The knowledge library keeps the published articles; here the
codes an article names for an item code are drafted into a rule set of the kind
`diagnosis_mapping` (one per HCPCS code), marked "needs your review". A person reviews and
approves it like any rule set; nothing reads a draft, and the extraction never approves.

The extraction is plain text matching, not a reading of the policy: it takes the ICD-10 codes
written with their dot (G47.33) in the article's text; a three-character category alone
(G47) or a code without its dot is not taken (it looks like a section number or an item
code). A reviewer adds what was missed.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from connect.modules.rules.domain.custom import OWNER
from connect.modules.rules.domain.rules import RuleKind
from connect.platform.common.errors import ValidationError

DIAGNOSIS_MAPPING = "diagnosis_mapping"
DX_SCOPE: tuple[str, ...] = ("hcpcs",)
MAX_CODES = 2000
MAX_GROUPS = 50
MAX_HCPCS = 50

_ICD = re.compile(r"(?<![A-Za-z0-9.])([A-TV-Z][0-9][0-9AB]\.[0-9A-TV-Z]{1,4})(?![A-Za-z0-9])")
_ICD_SHAPE = re.compile(r"^[A-TV-Z][0-9][0-9AB](?:\.[0-9A-TV-Z]{1,4})?$")
_HCPCS = re.compile(r"^[A-Z][0-9]{4}$")


@dataclass(frozen=True, slots=True)
class ArticleCodes:
    """One published article that names an item code: its key, title, the library release
    it is in, and its text (or the ICD-10 codes already listed in its body)."""

    key: str
    title: str
    release: str
    hcpcs: tuple[str, ...]
    text: str = ""
    listed: tuple[str, ...] = ()


def extract_icd10(text: str) -> tuple[str, ...]:
    """The ICD-10 codes written in the text, each once, in the order first seen."""
    found: list[str] = []
    for match in _ICD.finditer(text.upper()):
        code = match.group(1)
        if code not in found:
            found.append(code)
        if len(found) >= MAX_CODES:
            break
    return tuple(found)


def clean_hcpcs(values: Sequence[str]) -> tuple[str, ...]:
    codes = tuple(dict.fromkeys(v.strip().upper() for v in values if v.strip()))
    if not codes:
        raise ValidationError("name at least one item code (HCPCS)")
    if len(codes) > MAX_HCPCS:
        raise ValidationError(f"at most {MAX_HCPCS} item codes at a time")
    bad = [c for c in codes if not _HCPCS.match(c)]
    if bad:
        raise ValidationError(f"not item codes: {', '.join(bad)}")
    return codes


def draft_body(hcpcs: str, articles: Sequence[ArticleCodes]) -> dict[str, Any] | None:
    """The draft for one item code: one group per article that names it and lists codes.
    None when no article names an ICD-10 code for it."""
    groups: list[dict[str, Any]] = []
    sources: list[dict[str, str]] = []
    for article in articles:
        if hcpcs not in article.hcpcs:
            continue
        codes = tuple(dict.fromkeys((*article.listed, *extract_icd10(article.text))))
        if not codes:
            continue
        groups.append(
            {"name": f"{article.title or article.key} ({article.key})"[:200], "icd10": list(codes)}
        )
        sources.append({"article": article.key, "release": article.release})
    if not groups:
        return None
    return {"groups": groups[:MAX_GROUPS], "sources": sources[:MAX_GROUPS], "needs_review": True}


DX_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["groups"],
    "properties": {
        "groups": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["name", "icd10"],
                "properties": {
                    "name": {"type": "string"},
                    "icd10": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
        "sources": {"type": "array"},
        "needs_review": {"type": "boolean"},
    },
}


def clean_dx_mapping(body: Mapping[str, Any]) -> dict[str, Any]:
    raw = body.get("groups")
    if not isinstance(raw, list) or not raw:
        raise ValidationError("a mapping has at least one group of diagnosis codes")
    groups: list[dict[str, Any]] = []
    for entry in cast(list[Any], raw)[:MAX_GROUPS]:
        if not isinstance(entry, dict):
            raise ValidationError("each group has a name and its ICD-10 codes")
        group = cast(dict[str, Any], entry)
        name = " ".join(str(group.get("name") or "").split())[:200]
        if not name:
            raise ValidationError("name each group")
        codes_raw = group.get("icd10")
        if not isinstance(codes_raw, list) or not codes_raw:
            raise ValidationError(f"{name}: list at least one ICD-10 code")
        codes: list[str] = []
        for value in cast(list[Any], codes_raw)[:MAX_CODES]:
            code = str(value).strip().upper()
            if not _ICD_SHAPE.match(code):
                raise ValidationError(f"{code} is not an ICD-10 code (write it with its dot)")
            if code not in codes:
                codes.append(code)
        groups.append({"name": name, "icd10": codes})
    cleaned: dict[str, Any] = {"groups": groups, "needs_review": bool(body.get("needs_review"))}
    sources = body.get("sources")
    if isinstance(sources, list):
        cleaned["sources"] = [
            {"article": str(s.get("article", ""))[:40], "release": str(s.get("release", ""))[:100]}
            for s in cast(list[Any], sources)[:MAX_GROUPS]
            if isinstance(s, dict)
        ]
    return cleaned


def _scope_value(key: str, value: str) -> str:
    del key
    return value.upper()


DX_RULE_KIND = RuleKind(
    owner=OWNER,
    key=DIAGNOSIS_MAPPING,
    label="Diagnosis codes for an item (from policy articles)",
    scope_keys=DX_SCOPE,
    validate=clean_dx_mapping,
    required=DX_SCOPE,
    schema=DX_SCHEMA,
    description="For an item code, the ICD-10 codes that support it, in groups, drafted from"
    " the published Medicare billing and coding articles in the knowledge library. A draft"
    " needs your review: the extraction only matches codes in the text. Nothing reads it"
    " until a person approves it.",
    clean_value=_scope_value,
)
