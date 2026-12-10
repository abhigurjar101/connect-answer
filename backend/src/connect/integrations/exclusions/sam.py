"""SAM.gov exclusions: a stub until the organization has a SAM.gov account.

SAM.gov's Exclusions API needs a registered account and its own API key (and, for the
extract download, a system account). Until one is set up every lookup raises
`NotConnected`, which the directory records as "not checked" and gives to a person to
review. Needs: a SAM.gov account and API key, then an adapter written against the
Exclusions API.
"""

from __future__ import annotations

from connect.integrations.ports import ExclusionAnswer, ExclusionQuery, NotConnected

SOURCE = "sam"
NEEDS_ACCOUNT = "SAM.gov screening needs a SAM.gov account and API key; none is set up."


class SamExclusions:
    """`ExclusionList` for SAM.gov. Not connected: needs an account."""

    configured = False

    @property
    def source(self) -> str:
        return SOURCE

    def screen(self, query: ExclusionQuery) -> ExclusionAnswer:
        raise NotConnected(NEEDS_ACCOUNT)
