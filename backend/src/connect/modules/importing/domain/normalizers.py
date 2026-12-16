"""Deterministic validation and normalization while preserving raw source values."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import datetime

from connect.modules.importing.domain.models import FieldDataType, FieldDefinition, ValidationIssue

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s.]+(?:\.[^@\s.]+)+$")
_EMAIL_IN_TEXT = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_URL_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_DATE_SLASH_RE = re.compile(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})$")
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[T\s].*)?$")
_NUMBER_RE = re.compile(r"^[+-]?\d{1,3}(?:,\d{3})*(?:\.\d+)?$|^[+-]?\d+(?:\.\d+)?$")
_CURRENCY_RE = re.compile(r"^[\$€£¥₹]\s*[+-]?[\d,]+(?:\.\d{1,4})?$")
_BOOLEAN_TRUE = frozenset({"true", "yes", "y", "1", "on", "enabled"})
_BOOLEAN_FALSE = frozenset({"false", "no", "n", "0", "off", "disabled"})


def normalize_email(raw: str) -> tuple[str, str]:
    """Normalize email address; returns `(normalized, error_message)`."""
    text = raw.strip()
    if not text:
        return "", ""
    match = _EMAIL_IN_TEXT.search(text)
    candidate = (match.group(0) if match else text).strip().lower()
    if len(candidate) > 254 or not _EMAIL_RE.match(candidate):
        return text, "invalid email address"
    return candidate, ""


def normalize_phone_e164(raw: str, *, default_country_code: str = "1") -> tuple[str, str]:
    """Normalize phone into E.164 format when possible, keeping digits validation."""
    text = raw.strip()
    if not text:
        return "", ""
    # Strip trailing extension markers like 'ext 102' or 'x102'.
    core = re.split(r"(?i)\s*(?:ext\.?|x)\s*\d+$", text, maxsplit=1)[0].strip()
    has_plus = core.startswith("+")
    digits = re.sub(r"\D+", "", core)
    if not digits:
        return text, "invalid phone number"
    if core.startswith("00") and len(digits) > 9:
        digits = digits[2:]
        has_plus = True
    if has_plus:
        if 7 <= len(digits) <= 15:
            return f"+{digits}", ""
        return text, "invalid international phone length"
    if len(digits) == 10 and default_country_code == "1":
        return f"+1{digits}", ""
    if len(digits) == 11 and digits.startswith("1") and default_country_code == "1":
        return f"+{digits}", ""
    if 7 <= len(digits) <= 15:
        return f"+{default_country_code}{digits}" if len(digits) <= 10 else f"+{digits}", ""
    return text, "invalid phone number length"


def normalize_url(raw: str) -> tuple[str, str]:
    text = raw.strip()
    if not text:
        return "", ""
    if _URL_SCHEME_RE.match(text):
        lower = text.lower()
        if not (lower.startswith("http://") or lower.startswith("https://")):
            return text, "unsupported URL scheme"
        return text[:300], ""
    if "." not in text or " " in text:
        return text, "invalid URL"
    return f"https://{text}"[:300], ""


def infer_date_order(samples: Sequence[str]) -> str:
    """Detect MDY vs DMY across a column's sample values before parsing individual rows."""
    mdy_evidence = 0
    dmy_evidence = 0
    for sample in samples:
        match = _DATE_SLASH_RE.match(sample.strip())
        if not match:
            continue
        first, second = int(match.group(1)), int(match.group(2))
        if first > 12 >= second:
            dmy_evidence += 1
        elif second > 12 >= first:
            mdy_evidence += 1
    if dmy_evidence > mdy_evidence:
        return "DMY"
    return "MDY"


def normalize_date(raw: str, *, order_hint: str = "MDY") -> tuple[str, str]:
    text = raw.strip()
    if not text:
        return "", ""
    iso = _ISO_DATE_RE.match(text)
    if iso:
        try:
            parsed = datetime(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
            return parsed.strftime("%Y-%m-%d"), ""
        except ValueError:
            return text, "invalid date"
    slash = _DATE_SLASH_RE.match(text)
    if slash:
        a, b, yr = int(slash.group(1)), int(slash.group(2)), int(slash.group(3))
        if yr < 100:
            yr += 2000 if yr < 70 else 1900
        month, day = (b, a) if order_hint == "DMY" else (a, b)
        try:
            return datetime(yr, month, day).strftime("%Y-%m-%d"), ""
        except ValueError:
            # Try swapped if deterministic hint didn't fit this specific row.
            try:
                return datetime(yr, day, month).strftime("%Y-%m-%d"), ""
            except ValueError:
                return text, "invalid date"
    for fmt in ("%d %b %Y", "%b %d, %Y", "%B %d, %Y", "%d-%b-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d"), ""
        except ValueError:
            continue
    return text, "unrecognized date format"


def normalize_number(raw: str) -> tuple[str, str]:
    text = raw.strip()
    if not text:
        return "", ""
    cleaned = re.sub(r"[\s\$€£¥₹,]+", "", text)
    try:
        num = float(cleaned)
    except ValueError:
        return text, "invalid numeric value"
    if num.is_integer():
        return str(int(num)), ""
    return f"{num:.4f}".rstrip("0").rstrip("."), ""


def normalize_boolean(raw: str) -> tuple[str, str]:
    lower = raw.strip().lower()
    if not lower:
        return "", ""
    if lower in _BOOLEAN_TRUE:
        return "true", ""
    if lower in _BOOLEAN_FALSE:
        return "false", ""
    return raw.strip(), "invalid boolean value"


def infer_column_type(samples: Sequence[str]) -> FieldDataType:
    """Infer primitive data type from non-empty sample values."""
    non_empty = [s.strip() for s in samples if s and s.strip()][:50]
    if not non_empty:
        return "text"
    total = len(non_empty)
    if sum(1 for v in non_empty if normalize_email(v)[1] == "") * 2 > total:
        return "email"
    if sum(1 for v in non_empty if _CURRENCY_RE.match(v)) * 2 > total:
        return "currency"
    if sum(1 for v in non_empty if _NUMBER_RE.match(v)) * 2 > total and not any(
        re.search(r"[-()+\s]", v) for v in non_empty
    ):
        return "number"
    phone_hits = sum(
        1
        for v in non_empty
        if normalize_phone_e164(v)[1] == "" and re.search(r"\d{7,}", re.sub(r"\D", "", v))
    )
    if phone_hits * 2 > total:
        return "phone"
    if sum(1 for v in non_empty if normalize_date(v)[1] == "") * 2 > total:
        return "date"
    if sum(1 for v in non_empty if normalize_url(v)[1] == "" and "." in v) * 2 > total:
        return "url"
    if sum(1 for v in non_empty if normalize_boolean(v)[1] == "") * 2 > total:
        return "boolean"
    return "text"


def normalize_row(
    raw_by_target: Mapping[str, str],
    catalog: Mapping[str, FieldDefinition],
    *,
    date_order: str = "MDY",
) -> tuple[dict[str, str], list[ValidationIssue]]:
    """Validate and normalize mapped target fields while keeping non-breaking fallbacks."""
    normalized: dict[str, str] = {}
    errors: list[ValidationIssue] = []

    for key, raw in raw_by_target.items():
        cleaned = " ".join(raw.split()) if key != "notes" else raw.strip()
        if not cleaned:
            continue
        definition = catalog.get(key)
        dtype: FieldDataType = definition.data_type if definition else "text"
        if key == "email" or dtype == "email":
            val, err = normalize_email(cleaned)
            normalized[key] = val
            if err:
                errors.append(ValidationIssue(field=key, code="invalid_email", message=err))
        elif key == "phone" or dtype == "phone":
            val, err = normalize_phone_e164(cleaned)
            if err:
                # Preserve original phone string for manual review rather than failing whole row
                # unless it's declared strictly typed custom field.
                normalized[key] = cleaned[:40]
            else:
                normalized[key] = val
        elif key == "website" or dtype == "url":
            val, err = normalize_url(cleaned)
            normalized[key] = val if not err else cleaned[:200]
            if err:
                errors.append(ValidationIssue(field=key, code="invalid_url", message=err))
        elif dtype == "date":
            val, err = normalize_date(cleaned, order_hint=date_order)
            normalized[key] = val
            if err:
                errors.append(ValidationIssue(field=key, code="invalid_date", message=err))
        elif dtype in ("number", "currency"):
            val, err = normalize_number(cleaned)
            normalized[key] = val
            if err:
                errors.append(ValidationIssue(field=key, code="invalid_number", message=err))
        elif dtype == "boolean":
            val, err = normalize_boolean(cleaned)
            normalized[key] = val
            if err:
                errors.append(ValidationIssue(field=key, code="invalid_boolean", message=err))
        else:
            normalized[key] = cleaned[:2000]

    # Split full_name into first_name / last_name when first/last aren't explicitly mapped.
    full_name = normalized.get("full_name", "")
    if full_name and not normalized.get("first_name") and not normalized.get("last_name"):
        first, _, last = full_name.partition(" ")
        if first:
            normalized["first_name"] = first[:80]
        if last:
            normalized["last_name"] = last[:80]

    # Enforce adapter required fields (e.g. email or phone if adapter requires at least one).
    for key, definition in catalog.items():
        if definition.required and not normalized.get(key):
            errors.append(
                ValidationIssue(
                    field=key,
                    code="required",
                    message=f"{definition.label} is required",
                )
            )
    return normalized, errors
