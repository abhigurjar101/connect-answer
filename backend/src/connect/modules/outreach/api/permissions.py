"""What each Sam route asks of the person (the tenant permission catalog, D35).

Every route under `/tenants/{id}/sales-agent` declares one of these. The use cases keep
their own administrator checks; this is the first gate.
"""

from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import (
    SALES_AGENT_BRAIN,
    SALES_AGENT_EMAILS,
    SALES_AGENT_LEADS,
    SALES_AGENT_MAILBOX,
    SALES_AGENT_REPLIES,
    SALES_AGENT_REPORTS,
    SALES_AGENT_SENDING,
    SALES_AGENT_SETTINGS,
    Level,
)

SEE_SETTINGS = needs(SALES_AGENT_SETTINGS, Level.READ)
CHANGE_SETTINGS = needs(SALES_AGENT_SETTINGS, Level.WRITE)
SEE_LEADS = needs(SALES_AGENT_LEADS, Level.READ)
CHANGE_LEADS = needs(SALES_AGENT_LEADS, Level.WRITE)
SEE_EMAILS = needs(SALES_AGENT_EMAILS, Level.READ)
CHANGE_EMAILS = needs(SALES_AGENT_EMAILS, Level.WRITE)
SEE_BRAIN = needs(SALES_AGENT_BRAIN, Level.READ)
CHANGE_BRAIN = needs(SALES_AGENT_BRAIN, Level.WRITE)
SEE_MAILBOX = needs(SALES_AGENT_MAILBOX, Level.READ)
CHANGE_MAILBOX = needs(SALES_AGENT_MAILBOX, Level.WRITE)
SEE_SENDING = needs(SALES_AGENT_SENDING, Level.READ)
CHANGE_SENDING = needs(SALES_AGENT_SENDING, Level.WRITE)
SEE_REPLIES = needs(SALES_AGENT_REPLIES, Level.READ)
CHANGE_REPLIES = needs(SALES_AGENT_REPLIES, Level.WRITE)
SEE_REPORTS = needs(SALES_AGENT_REPORTS, Level.READ)
CHANGE_REPORTS = needs(SALES_AGENT_REPORTS, Level.WRITE)
