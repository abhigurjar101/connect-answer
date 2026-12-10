"""What each intake route asks of the person (the tenant permission catalog, D35)."""

from typing import Any

from connect.platform.auth.permissions import EXTENSION, needs
from connect.platform.security.catalog import (
    INTAKE_ORDERS,
    INTAKE_PATIENT_IDENTITY,
    INTAKE_REPORTS,
    INTAKE_REVIEW,
    INTAKE_SETTINGS,
    Level,
)

SEE_SETTINGS = needs(INTAKE_SETTINGS, Level.READ)
CHANGE_SETTINGS = needs(INTAKE_SETTINGS, Level.WRITE)
SEE_ORDERS = needs(INTAKE_ORDERS, Level.READ)
CHANGE_ORDERS = needs(INTAKE_ORDERS, Level.WRITE)
SEE_REVIEW = needs(INTAKE_REVIEW, Level.READ)
CHANGE_REVIEW = needs(INTAKE_REVIEW, Level.WRITE)
SEE_REPORTS = needs(INTAKE_REPORTS, Level.READ)
CHANGE_REPORTS = needs(INTAKE_REPORTS, Level.WRITE)
SEE_ORDER_LIST: dict[str, Any] = {
    "dependencies": SEE_ORDERS["dependencies"],
    "openapi_extra": {
        EXTENSION: [
            {"code": INTAKE_ORDERS, "level": "read"},
            {"code": INTAKE_PATIENT_IDENTITY, "level": "read"},
        ]
    },
}
"""The work list and the board: `intake.orders` read always. The patient's full name and
date of birth come only with `intake.patient_identity` read, which the route checks (W6;
decision of 1 December 2026, P29: that permission alone decides); without it, initials."""
