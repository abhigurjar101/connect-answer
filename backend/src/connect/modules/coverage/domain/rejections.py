"""A rejected check in plain words, for the person who must look at it.

A rejection names fields and payer reject codes, never the patient. The payer's codes are the
X12 reject reasons (AAA03) a payer gives in an eligibility answer.
"""

from __future__ import annotations

from collections.abc import Sequence

REJECT_CODES: dict[str, str] = {
    "41": "Authorization or access restrictions",
    "42": "Unable to respond at the current time",
    "43": "Invalid or missing provider identification",
    "44": "Invalid or missing provider name",
    "45": "Invalid or missing provider specialty",
    "47": "Invalid or missing provider state",
    "50": "Provider ineligible for inquiries",
    "51": "Provider not on file",
    "52": "Service dates not within the provider's plan enrollment",
    "56": "Inappropriate date",
    "57": "Invalid or missing date of service",
    "58": "Invalid or missing date of birth",
    "62": "Date of service not within the allowed inquiry period",
    "63": "Date of service in the future",
    "64": "Invalid or missing patient ID",
    "65": "Invalid or missing patient name",
    "67": "Patient not found",
    "71": "Patient birth date does not match the payer's record",
    "72": "Invalid or missing subscriber ID",
    "73": "Invalid or missing subscriber name",
    "75": "Subscriber not found",
    "76": "Duplicate subscriber ID",
    "77": "Subscriber found, patient not found",
    "78": "Subscriber not in the group or plan",
    "79": "Invalid participant identification",
    "97": "Invalid or missing provider address",
    "T4": "Payer name or identifier missing",
}


def _one(problem: str) -> str:
    field, _, code = problem.partition(":")
    field, code = field.strip(), code.strip()
    if field == "request" and code:
        # A reject code with no field is kept as `request:<code>`.
        field, code = code, ""
    if not code and field.upper() in REJECT_CODES:
        return f"payer code {field.upper()} ({REJECT_CODES[field.upper()]})"
    if not code and field.isdigit() and len(field) <= 3:
        return f"payer code {field}"
    name = field.replace("_", " ")
    if field and code:
        return f"{name} ({code})"
    return name or (f"payer code {code}" if code else "")


def rejection_words(problems: Sequence[str]) -> str:
    """The rejection's fields and codes in plain words, such as `payer code 50 (Provider
    ineligible for inquiries)`. Empty when the answer named none."""
    found: list[str] = []
    for problem in problems:
        words = _one(problem)
        if words and words not in found:
            found.append(words)
    return "; ".join(found[:5])
