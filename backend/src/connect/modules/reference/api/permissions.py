"""What each reference route asks of the person (the tenant permission catalog, D35).

Looking at the lists needs only membership of the organization, checked in
`dependencies.py`."""

from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import REFERENCE_LISTS_CHANGE, Level

CHANGE_LISTS = needs(REFERENCE_LISTS_CHANGE, Level.WRITE)
