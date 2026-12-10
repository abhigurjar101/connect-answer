"""What each integrations route asks of the person (the tenant permission catalog, D35)."""

from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import (
    INTEGRATIONS_CHANGE,
    INTEGRATIONS_LOG_SEE,
    INTEGRATIONS_RAW_SEE,
    INTEGRATIONS_RESULTS_CHANGE,
    INTEGRATIONS_RESULTS_SEE,
    INTEGRATIONS_SEE,
    INTEGRATIONS_SETTINGS_CHANGE,
    Level,
)

SEE = needs(INTEGRATIONS_SEE, Level.READ)
CHANGE = needs(INTEGRATIONS_CHANGE, Level.WRITE)
SETTINGS = needs(INTEGRATIONS_SETTINGS_CHANGE, Level.WRITE)
LOG_SEE = needs(INTEGRATIONS_LOG_SEE, Level.READ)
RAW_SEE = needs(INTEGRATIONS_RAW_SEE, Level.READ)
RESULTS_SEE = needs(INTEGRATIONS_RESULTS_SEE, Level.READ)
RESULTS_CHANGE = needs(INTEGRATIONS_RESULTS_CHANGE, Level.WRITE)
