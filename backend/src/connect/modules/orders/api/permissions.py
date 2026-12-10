"""What each order route asks of the person (the tenant permission catalog, D35)."""

from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import (
    ORDERS_APPROVE,
    ORDERS_CHANGE,
    ORDERS_MEDICAL_CHANGE,
    ORDERS_MEDICAL_SEE,
    ORDERS_SEE,
    ORDERS_SHIPMENTS_CHANGE,
    Level,
)

SEE = needs(ORDERS_SEE, Level.READ)
CHANGE = needs(ORDERS_CHANGE, Level.WRITE)
MEDICAL_SEE = needs(ORDERS_MEDICAL_SEE, Level.READ)
MEDICAL_CHANGE = needs(ORDERS_MEDICAL_CHANGE, Level.WRITE)
SHIPMENTS_CHANGE = needs(ORDERS_SHIPMENTS_CHANGE, Level.WRITE)
APPROVE = needs(ORDERS_APPROVE, Level.WRITE)
