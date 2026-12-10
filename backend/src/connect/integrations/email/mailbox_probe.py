"""Checking a mailbox an organization set up, for the Mailboxes screen.

`GraphMailboxProbe` reads the mailbox's folder names with the platform's own Entra app
(`graph_tenant_id`, `graph_client_id`, `graph_client_secret`, application permission
`Mail.Read`), the same app that reads fax mailboxes. Only GET requests; nothing in the
mailbox is changed. It needs the owner's Microsoft 365 account: the app registered in
their tenant with admin consent, and an Exchange application access policy limiting it to
the mailboxes named. Without the three settings it says "not set up".

`FakeMailboxProbe` stands in on a developer's machine and in tests: any address at
`example.test` works, `refused@example.test` is refused, `down@example.test` does not
answer. Nothing leaves the machine.
"""

from __future__ import annotations

import httpx

from connect.integrations.email.graph_mailbox import GraphAppFaxMailbox
from connect.integrations.ports import MailboxAuthError
from connect.platform.common.errors import IntegrationNotConfigured, ServiceUnavailableError


class GraphMailboxProbe:
    def __init__(
        self,
        *,
        tenant_id: str,
        client_id: str,
        client_secret: str,
        client: httpx.Client | None = None,
    ) -> None:
        self._tenant_id = tenant_id.strip()
        self._client_id = client_id.strip()
        self._secret = client_secret.strip()
        self._client = client

    @property
    def configured(self) -> bool:
        return bool(self._tenant_id and self._client_id and self._secret)

    def folders(self, *, mailbox: str) -> list[str]:
        if not self.configured:
            raise IntegrationNotConfigured("the platform's Microsoft 365 app is not set up")
        reader = GraphAppFaxMailbox(
            tenant_id=self._tenant_id,
            client_id=self._client_id,
            client_secret=self._secret,
            mailbox=mailbox,
            client=self._client,
        )
        return reader.folder_names()


class FakeMailboxProbe:
    """A made-up mailbox service for a developer's machine and tests."""

    configured = True

    def __init__(self, folders: tuple[str, ...] = ("Inbox", "Faxes", "Referrals")) -> None:
        self._folders = folders
        self.asked: list[str] = []

    def folders(self, *, mailbox: str) -> list[str]:
        self.asked.append(mailbox)
        address = mailbox.strip().lower()
        if address.startswith("refused@"):
            raise MailboxAuthError("the mailbox refused the app")
        if address.startswith("down@"):
            raise ServiceUnavailableError("We could not reach Microsoft. Try again later.")
        if not address.endswith("@example.test"):
            raise MailboxAuthError("Microsoft could not find the mailbox.")
        return list(self._folders)
