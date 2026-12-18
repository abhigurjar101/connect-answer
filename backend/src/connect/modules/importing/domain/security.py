"""Security guards for file uploads, CSV formula escaping, and LLM prompt sanitization."""

from __future__ import annotations

import os
import re

from connect.platform.common.errors import ValidationError

BLOCKED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".exe",
        ".dll",
        ".bat",
        ".cmd",
        ".sh",
        ".ps1",
        ".vbs",
        ".js",
        ".msi",
        ".com",
        ".scr",
        ".jar",
    }
)

ALLOWED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".csv",
        ".tsv",
        ".tab",
        ".txt",
        ".xlsx",
        ".xlsm",
        ".xls",
        ".ods",
        ".json",
        ".jsonl",
        ".ndjson",
        ".xml",
        ".vcf",
        ".docx",
        ".pdf",
        ".html",
        ".htm",
        ".rtf",
        ".md",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".tiff",
        ".tif",
        ".bmp",
        ".gif",
        ".zip",
    }
)

_SLUG_CLEAN = re.compile(r"[^a-z0-9_]+")
_SLUG_VALID = re.compile(r"^[a-z][a-z0-9_]{1,62}$")
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

_RESERVED_KEYS: frozenset[str] = frozenset(
    {
        "id",
        "tenant_id",
        "status",
        "source",
        "created_at",
        "updated_at",
        "do_not_contact",
        "unsubscribed",
        "bounced",
        "custom_fields",
        "owner_id",
        "consent",
    }
)


def clean_filename(filename: str) -> str:
    stripped = _CONTROL_CHARS.sub("", filename)
    base = os.path.basename(stripped.replace("\\", "/")).strip()
    if not base:
        raise ValidationError("choose a file with a valid name")
    return base[:255]


def validate_upload_metadata(filename: str, data: bytes, *, max_bytes: int) -> str:
    """Verify non-empty size bounds, extension allowlist, and basic magic-byte safety."""
    name = clean_filename(filename)
    if not data:
        raise ValidationError("this file is empty")
    if len(data) > max_bytes:
        limit_mb = max(1, max_bytes // 1_000_000)
        raise ValidationError(
            f"this file is larger than {limit_mb} MB. Split it into smaller files"
        )
    _, ext = os.path.splitext(name.lower())
    if ext in BLOCKED_EXTENSIONS:
        raise ValidationError("executable or script files are not allowed")
    if ext and ext not in ALLOWED_EXTENSIONS:
        raise ValidationError(f"unsupported file format: {ext}")
    # PE / ELF / Mach-O executable magic signatures are always refused regardless of extension.
    if (
        data[:2] == b"MZ"
        or data[:4] == b"\x7fELF"
        or data[:4] in {b"\xfe\xed\xfa\xce", b"\xcf\xfa\xed\xfe"}
    ):
        raise ValidationError("executable content is not allowed")
    if ext in {".xlsx", ".xlsm", ".ods", ".docx", ".zip"} and data[:4] != b"PK\x03\x04":
        raise ValidationError(f"{name} does not match the {ext} file signature")
    if ext == ".pdf" and not data.lstrip()[:5].startswith(b"%PDF-"):
        raise ValidationError(f"{name} is not a valid PDF file")
    return name


def escape_formula_cell(value: str) -> str:
    """Neutralize spreadsheet formula injection (=, +, -, @, tab, CR) on CSV/XLSX export."""
    if not value:
        return ""
    if value[0] in _FORMULA_PREFIXES:
        return "'" + value
    return value


def sanitize_field_key(raw: str) -> str:
    """Convert an arbitrary column header into a safe custom field key."""
    lowered = _SLUG_CLEAN.sub("_", raw.strip().lower()).strip("_")
    lowered = re.sub(r"_+", "_", lowered)
    if not lowered:
        return "custom_field"
    if not lowered[0].isalpha():
        lowered = f"cf_{lowered}"
    candidate = lowered[:63]
    if candidate in _RESERVED_KEYS:
        candidate = f"cf_{candidate}"[:63]
    if not _SLUG_VALID.match(candidate):
        return "custom_field"
    return candidate


_PROMPT_INJECTION = re.compile(
    r"(?:ignore|disregard|forget)\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?"
    r"|<[^>]{0,80}>"
    r"|\b(?:system|assistant)\s*:",
    re.I,
)


def sanitize_for_prompt(value: str, *, max_len: int = 80) -> str:
    """Strip control chars, tag breakouts, and prompt-injection phrases sent to an LLM."""
    cleaned = _CONTROL_CHARS.sub(" ", value)
    cleaned = _PROMPT_INJECTION.sub(" ", cleaned)
    cleaned = " ".join(cleaned.split())
    return cleaned[:max_len]
