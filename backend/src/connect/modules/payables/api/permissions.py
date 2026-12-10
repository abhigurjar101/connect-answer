"""What each payables route asks of the person (the tenant permission catalog, D35)."""

from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import (
    PAYABLES_APPROVE,
    PAYABLES_CHANGE,
    PAYABLES_PAY,
    PAYABLES_SEE,
    PAYABLES_SETTINGS_CHANGE,
    Level,
)

SEE = needs(PAYABLES_SEE, Level.READ)
CHANGE = needs(PAYABLES_CHANGE, Level.WRITE)
APPROVE = needs(PAYABLES_APPROVE, Level.WRITE)
PAY = needs(PAYABLES_PAY, Level.WRITE)
SETTINGS = needs(PAYABLES_SETTINGS_CHANGE, Level.WRITE)
