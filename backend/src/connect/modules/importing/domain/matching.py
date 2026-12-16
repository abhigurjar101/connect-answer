"""Order-invariant hashing, composite identity keys, and fuzzy candidate scoring."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from difflib import SequenceMatcher

_SPACE_NORM = re.compile(r"[_\-.\s:]+")


def normalize_header_token(header: str) -> str:
    return " ".join(_SPACE_NORM.sub(" ", header.strip().lower()).split())


def header_signature(headers: Sequence[str]) -> str:
    """Order-invariant fingerprint of normalized headers (column reordering invariant)."""
    canonical = sorted(normalize_header_token(h) for h in headers if normalize_header_token(h))
    joined = "|".join(canonical)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:24]


def jaccard_similarity(left: Sequence[str], right: Sequence[str]) -> float:
    a = {normalize_header_token(item) for item in left if normalize_header_token(item)}
    b = {normalize_header_token(item) for item in right if normalize_header_token(item)}
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def canonical_row_hash(payload: Mapping[str, str]) -> str:
    """Content fingerprint independent of filename, row position, or column order."""
    items = sorted((k, " ".join(v.split()).lower()) for k, v in payload.items() if v.strip())
    joined = "\n".join(f"{k}={v}" for k, v in items)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def _norm_text(value: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9\s]+", " ", value.lower()).split())


def _company_key(company: str) -> str:
    tokens = [
        tok
        for tok in _norm_text(company).split()
        if tok not in {"inc", "llc", "ltd", "corp", "co", "company", "group"}
    ]
    return " ".join(tokens)


def compute_identity_keys(payload: Mapping[str, str]) -> dict[str, str]:
    """Compute multi-tier identity lookup tokens for deduplication and locking."""
    keys: dict[str, str] = {}
    email = payload.get("email", "").strip().lower()
    if email:
        keys["email"] = email
    phone = payload.get("phone", "").strip()
    if phone.startswith("+") and len(phone) >= 8:
        keys["phone_e164"] = phone
    external_id = payload.get("external_id", "").strip()
    if external_id:
        keys["external_id"] = external_id

    first = _norm_text(payload.get("first_name", ""))
    last = _norm_text(payload.get("last_name", ""))
    full = _norm_text(payload.get("full_name", "")) or f"{first} {last}".strip()
    company = _company_key(payload.get("company", ""))

    if full and company:
        raw_comp = f"{full}|{company}"
        keys["composite_name_company"] = hashlib.sha256(raw_comp.encode("utf-8")).hexdigest()[:24]

    phone_digits = re.sub(r"\D+", "", phone)
    if full and len(phone_digits) >= 7:
        tail = phone_digits[-10:]
        raw_phone = f"{full}|{tail}"
        keys["composite_name_phone"] = hashlib.sha256(raw_phone.encode("utf-8")).hexdigest()[:24]

    return keys


def fuzzy_record_similarity(
    incoming: Mapping[str, str],
    existing: Mapping[str, str],
) -> float:
    """Conservative fuzzy similarity for borderline candidate review (never silent merge)."""
    score_parts: list[tuple[float, float]] = []
    inc_name = _norm_text(
        incoming.get("full_name")
        or f"{incoming.get('first_name', '')} {incoming.get('last_name', '')}"
    )
    ext_name = _norm_text(
        existing.get("full_name")
        or f"{existing.get('first_name', '')} {existing.get('last_name', '')}"
    )
    if inc_name and ext_name:
        score_parts.append((SequenceMatcher(None, inc_name, ext_name).ratio(), 0.5))

    inc_comp = _company_key(incoming.get("company", ""))
    ext_comp = _company_key(existing.get("company", ""))
    if inc_comp and ext_comp:
        score_parts.append((SequenceMatcher(None, inc_comp, ext_comp).ratio(), 0.3))

    inc_email = incoming.get("email", "").strip().lower()
    ext_email = existing.get("email", "").strip().lower()
    if inc_email and ext_email:
        score_parts.append((SequenceMatcher(None, inc_email, ext_email).ratio(), 0.2))

    if not score_parts:
        return 0.0
    total_weight = sum(w for _, w in score_parts)
    return sum(s * w for s, w in score_parts) / total_weight
