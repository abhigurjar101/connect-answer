"""What each billing route asks of the person (the tenant permission catalog, D35)."""

from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import (
    BILLING_CLAIMS_CHANGE,
    BILLING_CLAIMS_SUBMIT,
    BILLING_PAYMENTS_POST,
    BILLING_PAYMENTS_REFUND,
    BILLING_PRICING_CHANGE,
    BILLING_SEE,
    BILLING_SETTINGS_CHANGE,
    BILLING_WRITEOFFS_APPROVE,
    COVERAGE_CHANGE,
    COVERAGE_SEE,
    Level,
)

SEE = needs(BILLING_SEE, Level.READ)
PRICING = needs(BILLING_PRICING_CHANGE, Level.WRITE)
CLAIMS = needs(BILLING_CLAIMS_CHANGE, Level.WRITE)
SUBMIT = needs(BILLING_CLAIMS_SUBMIT, Level.WRITE)
SETTINGS = needs(BILLING_SETTINGS_CHANGE, Level.WRITE)
PAYMENTS = needs(BILLING_PAYMENTS_POST, Level.WRITE)
REFUND = needs(BILLING_PAYMENTS_REFUND, Level.WRITE)
APPROVE_WRITE_OFFS = needs(BILLING_WRITEOFFS_APPROVE, Level.WRITE)
ENROLLMENT_SEE = needs(COVERAGE_SEE, Level.READ)
"""An 834's proposed steps name people and their policies: coverage's own permission."""
ENROLLMENT_APPLY = needs(COVERAGE_CHANGE, Level.WRITE)
