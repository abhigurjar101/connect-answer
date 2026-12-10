"""What each team chat route asks of the person (the tenant permission catalog)."""

from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import (
    CHAT_OUTSIDE,
    CHAT_SETTINGS_CHANGE,
    CHAT_USE,
    CHAT_WEBSITE_CHANGE,
    Level,
)

SEE = needs(CHAT_USE, Level.READ)
USE = needs(CHAT_USE, Level.WRITE)
OUTSIDE = needs(CHAT_OUTSIDE, Level.WRITE)
SETTINGS = needs(CHAT_SETTINGS_CHANGE, Level.WRITE)
WEBSITE = needs(CHAT_WEBSITE_CHANGE, Level.WRITE)
