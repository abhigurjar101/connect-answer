"""What each directory route asks of the person (the tenant permission catalog, D35)."""

from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import DIRECTORY_CHANGE, DIRECTORY_SEE, Level

SEE = needs(DIRECTORY_SEE, Level.READ)
CHANGE = needs(DIRECTORY_CHANGE, Level.WRITE)
