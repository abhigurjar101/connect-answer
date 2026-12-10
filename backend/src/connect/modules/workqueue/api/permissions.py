"""What each work queue route asks of the person (the tenant permission catalog, D35)."""

from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import (
    WORKQUEUE_CHANGE,
    WORKQUEUE_ROTATION_CHANGE,
    WORKQUEUE_SEE,
    Level,
)

SEE = needs(WORKQUEUE_SEE, Level.READ)
CHANGE = needs(WORKQUEUE_CHANGE, Level.WRITE)
ROTATION = needs(WORKQUEUE_ROTATION_CHANGE, Level.WRITE)
