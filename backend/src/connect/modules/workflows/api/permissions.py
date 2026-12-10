"""What each workflow route asks of the person (the tenant permission catalog, D35)."""

from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import (
    WORKFLOWS_APPROVE,
    WORKFLOWS_CHANGE,
    WORKFLOWS_MESSAGES,
    WORKFLOWS_MOVE,
    WORKFLOWS_SEE,
    Level,
)

SEE = needs(WORKFLOWS_SEE, Level.READ)
CHANGE = needs(WORKFLOWS_CHANGE, Level.WRITE)
APPROVE = needs(WORKFLOWS_APPROVE, Level.WRITE)
MOVE = needs(WORKFLOWS_MOVE, Level.WRITE)
MESSAGES = needs(WORKFLOWS_MESSAGES, Level.WRITE)
