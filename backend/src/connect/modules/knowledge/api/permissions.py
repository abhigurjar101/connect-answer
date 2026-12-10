"""What each knowledge route asks of the person (the tenant permission catalog, D35), and the
staff permissions the library's staff routes ask for."""

from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import (
    KNOWLEDGE_RULES_PROPOSE,
    KNOWLEDGE_SEE,
    KNOWLEDGE_SOURCES_CHANGE,
    KNOWLEDGE_SOURCES_REVIEW,
    Level,
)
from connect.platform.security.permissions import Permission

SEE = needs(KNOWLEDGE_SEE, Level.READ)
SOURCES_CHANGE = needs(KNOWLEDGE_SOURCES_CHANGE, Level.WRITE)
SOURCES_REVIEW = needs(KNOWLEDGE_SOURCES_REVIEW, Level.WRITE)
PROPOSE = needs(KNOWLEDGE_RULES_PROPOSE, Level.WRITE)

STAFF_READ: Permission = "loader.read"
"""Looking at the library: staff who look at the data loader look at the library."""
STAFF_MANAGE: Permission = "loader.manage"
"""Loading, approving, publishing, rejecting and rolling back releases, and changing a
source: the staff who load records. Every change is written to the staff audit log."""
