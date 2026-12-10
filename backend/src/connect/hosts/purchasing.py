"""Sending a purchase order to its vendor: by email, EDI or a manufacturer's portal.

No vendor is connected. On a developer's machine (`CONNECT_ENV=local`) the local fake in
`connect.integrations.purchasing.fake` stands in, one per process; anywhere else there is
none, and sending by email, EDI or a portal answers "not set up" so a person sends the
order another way and records it. Each real adapter needs an outside account: the mail
sender for email, a trading-partner agreement for EDI, a portal login for a portal.
"""

from __future__ import annotations

from functools import cache

from connect.integrations.ports import VendorOrdering
from connect.integrations.purchasing.fake import FakeVendorOrdering
from connect.platform.config.settings import Settings


@cache
def _fake() -> FakeVendorOrdering:
    return FakeVendorOrdering()


def build_vendor_ordering(settings: Settings) -> VendorOrdering | None:
    if settings.env == "local":
        return _fake()
    return None
