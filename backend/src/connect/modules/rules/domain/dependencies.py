"""Which catalog checks rest on another's answer (master prompt v4, section 5: dependencies).

The catalog's own `depends_on` is kept with each entry; where it names none, this starter
list says which check must be on for another to mean something (a signature check needs a
prescription to look at). It is advice shown when a person switches a check on or off in
the Check Studio; it never switches anything itself. It needs a DME billing and compliance
expert's review.
"""

from __future__ import annotations

from collections.abc import Mapping

from connect.modules.rules.domain.catalog import BY_KEY, CatalogCheck

STARTER_DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "s3.signature": ("s3.prescription_exists",),
    "s3.date": ("s3.prescription_exists",),
    "s3.wopd": ("s3.prescription_exists",),
    "s3.documentation_dates": ("s3.clinical_documentation",),
    "s3.medicare_ordering_enrollment": ("s2.ordering_physician_identity",),
    "s3.diagnosis_product_compatibility": ("s2.hcpcs",),
    "s4.auth_dates": ("s4.auth_status",),
    "s4.approved_hcpcs_units": ("s4.auth_status",),
    "s6.confirm_appointment": ("s6.schedule",),
    "s6.completed_setup": ("s6.schedule",),
    "s6.education": ("s6.completed_setup",),
    "s7.modifiers": ("s7.billing_codes",),
    "s7.auth_vs_billed": ("s4.auth_status",),
}
"""A starter list: needs your review."""


def dependencies_of(check: CatalogCheck) -> tuple[str, ...]:
    """The checks this one rests on: the catalog's own list, else the starter list's."""
    found = check.depends_on or STARTER_DEPENDENCIES.get(check.key, ())
    return tuple(k for k in found if k in BY_KEY)


def dependents_of(key: str) -> tuple[str, ...]:
    """The checks that rest on this one."""
    return tuple(c.key for c in BY_KEY.values() if key in dependencies_of(c))


def dependency_notes(check: CatalogCheck, severity: str, current: Mapping[str, str]) -> list[str]:
    """What a person should know before switching `check` to `severity`, given what every
    order uses now (`current`, by catalog key): a check it rests on that is off, or checks
    that rest on it and stay on when it goes off."""
    notes: list[str] = []
    on = severity != "off"

    def is_off(key: str) -> bool:
        return current.get(key, "off") in ("off", "not available yet")

    if on:
        for key in dependencies_of(check):
            if is_off(key):
                notes.append(f"it rests on '{BY_KEY[key].label}', which is off for every order")
    else:
        for key in dependents_of(check.key):
            if not is_off(key):
                notes.append(f"'{BY_KEY[key].label}' rests on it and stays on")
    return notes
