"""What each reporting route asks of the person (the tenant permission catalog, D35).
Each report also needs its owner module's own permission, checked by the service."""

from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import (
    REPORTING_DASHBOARDS_CHANGE,
    REPORTING_EXPORT,
    REPORTING_SEE,
    Level,
)

SEE = needs(REPORTING_SEE, Level.READ)
EXPORT = needs(REPORTING_EXPORT, Level.READ)
DASHBOARDS = needs(REPORTING_DASHBOARDS_CHANGE, Level.WRITE)
