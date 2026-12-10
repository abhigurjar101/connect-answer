"""What each CRM route asks of the person (the tenant permission catalog, D35)."""

from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import (
    CRM_CHANGE,
    CRM_OPPORTUNITIES_APPROVE,
    CRM_SEE,
    CRM_SETTINGS_CHANGE,
    Level,
)

SEE = needs(CRM_SEE, Level.READ)
CHANGE = needs(CRM_CHANGE, Level.WRITE)
SETTINGS = needs(CRM_SETTINGS_CHANGE, Level.WRITE)
APPROVE = needs(CRM_OPPORTUNITIES_APPROVE, Level.WRITE)
