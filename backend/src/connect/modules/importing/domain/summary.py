"""[DOMAIN - SUMMARY RULES] Result model, tolerant model-output parsing, clinical document
classification, and an extractive fallback that needs no AI.

Pure functions only. Nothing here reads a file, calls a model, or logs document text.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

SummarySource = Literal["ai", "extractive"]

MAX_OVERVIEW_CHARS = 1_200
MAX_POINTS = 10
MAX_SECTIONS = 8
MAX_ENTITY_VALUES = 12
MAX_ITEM_CHARS = 400

ENTITY_KEYS: tuple[str, ...] = (
    "patients",
    "providers",
    "organizations",
    "diagnoses",
    "medications",
    "procedures",
    "dates",
    "contacts",
)

_FENCE = re.compile(r"^```[a-zA-Z0-9_-]*\s*|\s*```$")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_EMAIL = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}")
_DATE = re.compile(
    r"\b(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2}"
    r"|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.? \d{1,2},? \d{4})\b"
)
_KEY_VALUE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9 /&()'-]{1,40}):\s*(\S.{0,300})$")

_KV_ENTITY: dict[str, str] = {
    "patient": "patients",
    "patient name": "patients",
    "name": "patients",
    "provider": "providers",
    "physician": "providers",
    "doctor": "providers",
    "referring physician": "providers",
    "referring provider": "providers",
    "ordering provider": "providers",
    "clinic": "organizations",
    "facility": "organizations",
    "hospital": "organizations",
    "practice": "organizations",
    "organization": "organizations",
    "company": "organizations",
    "diagnosis": "diagnoses",
    "dx": "diagnoses",
    "icd-10": "diagnoses",
    "icd10": "diagnoses",
    "medication": "medications",
    "medications": "medications",
    "rx": "medications",
    "procedure": "procedures",
    "cpt": "procedures",
    "order": "procedures",
}

_DOCUMENT_TYPE_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Referral", ("referral", "referred by", "referring")),
    ("Lab report", ("lab result", "specimen", "reference range", "hemoglobin", "cbc")),
    ("Discharge summary", ("discharge summary", "discharged", "hospital course")),
    ("Prescription or order", ("prescription", "dispense", "refills", "rx:", "order for")),
    ("Insurance or claim form", ("insurance", "claim", "policy number", "member id", "payer")),
    ("Clinical note", ("assessment", "plan:", "history of present illness", "chief complaint")),
    ("Imaging report", ("impression", "radiology", "mri", "ct scan", "x-ray", "ultrasound")),
    ("Invoice", ("invoice", "amount due", "bill to", "subtotal")),
    ("Contact list", ("email", "phone", "contact")),
)


@dataclass(frozen=True, slots=True)
class SummarySection:
    heading: str
    summary: str


@dataclass(frozen=True, slots=True)
class DocumentSummary:
    """What an uploaded file says, in a form that can be shown to staff."""

    filename: str
    document_type: str
    title: str
    overview: str
    key_points: tuple[str, ...] = ()
    sections: tuple[SummarySection, ...] = ()
    entities: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    action_items: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    source: SummarySource = "extractive"
    text_source: str = ""
    model: str = ""
    characters_read: int = 0
    truncated: bool = False


@dataclass
class _DisplayLimits:
    """Omit oversized facts as a unit: cutting a number can change a dose."""

    shortened: bool = False

    def field(self, value: object, limit: int) -> str:
        if not isinstance(value, str):
            return ""
        text = " ".join(value.split())
        if len(text) > limit:
            self.shortened = True
            return ""
        return text

    def overview(self, text: str) -> str:
        if len(text) <= MAX_OVERVIEW_CHARS:
            return text
        self.shortened = True
        sentences = _SENTENCE_SPLIT.split(text)
        complete: list[str] = []
        remaining = MAX_OVERVIEW_CHARS
        for sentence in sentences:
            if len(sentence) > remaining:
                break
            complete.append(sentence)
            remaining -= len(sentence) + 1
        return " ".join(complete) or "This passage is too long to preview. Check the original."

    def items(
        self, value: object, *, limit: int, item_chars: int = MAX_ITEM_CHARS
    ) -> tuple[str, ...]:
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, Sequence) or isinstance(value, bytes):
            return ()
        seen: set[str] = set()
        out: list[str] = []
        for item in value:
            text = self.field(item, item_chars)
            key = text.lower()
            if text and key not in seen:
                if len(out) == limit:
                    self.shortened = True
                    break
                seen.add(key)
                out.append(text)
        return tuple(out)

    def warnings(self, existing: Sequence[str]) -> tuple[str, ...]:
        if self.shortened:
            return (*existing, "The preview was shortened. Check the original for omitted details.")
        return tuple(existing)


def _json_object(raw: str) -> dict[str, Any]:
    cleaned = _FENCE.sub("", raw.strip())
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("the model did not return a JSON object")
    try:
        parsed = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError("the model returned unreadable JSON") from exc
    if not isinstance(parsed, dict):
        raise ValueError("the model returned an unexpected shape")
    return parsed


def parse_summary_json(
    raw: str,
    *,
    filename: str,
    text_source: str,
    model: str,
    characters_read: int,
    truncated: bool,
    extra_warnings: Sequence[str] = (),
) -> DocumentSummary:
    """Turn a model answer into a bounded `DocumentSummary`. Raises `ValueError` when the answer
    holds no usable overview, so the caller can fall back to the extractive summary."""
    data = _json_object(raw)
    raw_overview = data.get("overview") or data.get("summary")
    if not isinstance(raw_overview, str) or not raw_overview.strip():
        raise ValueError("the model returned no overview")
    bounds = _DisplayLimits()
    overview = bounds.overview(" ".join(raw_overview.split()))

    sections: list[SummarySection] = []
    raw_sections = data.get("sections")
    if isinstance(raw_sections, list):
        bounds.shortened |= len(raw_sections) > MAX_SECTIONS
        for item in raw_sections[:MAX_SECTIONS]:
            if not isinstance(item, dict):
                continue
            heading = bounds.field(item.get("heading"), 120)
            body = bounds.field(item.get("summary") or item.get("content"), 700)
            if heading and body:
                sections.append(SummarySection(heading=heading, summary=body))

    entities: dict[str, tuple[str, ...]] = {}
    raw_entities = data.get("entities")
    if isinstance(raw_entities, dict):
        for key in ENTITY_KEYS:
            values = bounds.items(raw_entities.get(key), limit=MAX_ENTITY_VALUES, item_chars=160)
            if values:
                entities[key] = values

    warnings = (*extra_warnings, *bounds.items(data.get("warnings"), limit=6))
    document_type = bounds.field(data.get("document_type"), 80) or "Document"
    title = bounds.field(data.get("title"), 160)
    points = bounds.items(data.get("key_points"), limit=MAX_POINTS)
    actions = bounds.items(data.get("action_items"), limit=MAX_POINTS)
    return DocumentSummary(
        filename=filename,
        document_type=document_type,
        title=title,
        overview=overview,
        key_points=points,
        sections=tuple(sections),
        entities=entities,
        action_items=actions,
        warnings=bounds.warnings(tuple(dict.fromkeys(warnings))),
        source="ai",
        text_source=text_source,
        model=model,
        characters_read=characters_read,
        truncated=truncated or bounds.shortened,
    )


_CLINICAL_DOCUMENT_TYPES = frozenset(
    {
        "referral",
        "lab report",
        "discharge summary",
        "prescription or order",
        "clinical note",
        "imaging report",
        "insurance or claim form",
    }
)


def guess_document_type(text: str) -> str:
    """Best-effort label from document words (extractive path and lead-import guards)."""
    lowered = text.lower()
    best, best_hits = "Document", 0
    for label, hints in _DOCUMENT_TYPE_HINTS:
        hits = sum(1 for hint in hints if hint in lowered)
        if hits > best_hits:
            best, best_hits = label, hits
    return best


def is_clinical_document_type(document_type: str) -> bool:
    """True for clinical labels that must not be confirmed as outreach leads."""
    lowered = document_type.strip().lower()
    if not lowered:
        return False
    if lowered in _CLINICAL_DOCUMENT_TYPES:
        return True
    # LLM labels may be longer, e.g. "Referral letter" or "Clinical referral".
    return any(label in lowered or lowered in label for label in _CLINICAL_DOCUMENT_TYPES)


def _guess_document_type(text: str) -> str:
    return guess_document_type(text)


def extractive_summary(
    text: str,
    *,
    filename: str,
    text_source: str,
    characters_read: int,
    truncated: bool,
    warnings: Sequence[str] = (),
) -> DocumentSummary:
    """A plain summary built from the document's own words, used when no model answers."""
    flat = " ".join(text.split())
    # A short sentence can contain the entire finding, e.g. "No pneumonia."
    sentences = [
        sentence
        for line in text.splitlines()
        for sentence in _SENTENCE_SPLIT.split(" ".join(line.split()))
        if sentence
    ]
    bounds = _DisplayLimits(shortened=len(flat) > MAX_OVERVIEW_CHARS)
    overview = bounds.overview(" ".join(sentences[:3]) if bounds.shortened else flat)
    sections: tuple[SummarySection, ...] = ()
    if bounds.shortened and not truncated and len(sentences) >= 5:
        ending = bounds.field(" ".join(sentences[-2:]), 700)
        if ending:
            sections = (SummarySection(heading="End of document (extract)", summary=ending),)

    entities: dict[str, list[str]] = {key: [] for key in ENTITY_KEYS}
    points: list[str] = []
    for line in text.splitlines():
        match = _KEY_VALUE.match(line)
        if not match:
            continue
        label, value = match.group(1).strip().lower(), match.group(2)
        bucket = _KV_ENTITY.get(label)
        if bucket and value:
            entities[bucket].append(value)
        if len(points) < MAX_POINTS and value:
            points.append(f"{match.group(1).strip()}: {value}")

    entities["contacts"].extend(_EMAIL.findall(text)[:6])
    entities["contacts"].extend(_PHONE.findall(text)[:6])
    entities["dates"].extend(_DATE.findall(text)[:MAX_ENTITY_VALUES])

    if not points and len(flat) > MAX_OVERVIEW_CHARS:
        points = sentences[3:8]

    cleaned_entities = {
        key: bounds.items(values, limit=MAX_ENTITY_VALUES, item_chars=160)
        for key, values in entities.items()
        if values
    }
    notice = "Automatic AI summary was not available, so this is an extract of the document."
    return DocumentSummary(
        filename=filename,
        document_type=_guess_document_type(text),
        title="",
        overview=overview or "No readable text was found in this document.",
        key_points=bounds.items(points, limit=MAX_POINTS),
        sections=sections,
        entities=cleaned_entities,
        warnings=bounds.warnings((*warnings, notice)),
        source="extractive",
        text_source=text_source,
        characters_read=characters_read,
        truncated=truncated or bounds.shortened,
    )
