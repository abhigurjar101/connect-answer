"""Each client's account at a fax vendor, kept in the platform's secret store.

One secret per client and vendor, named `tenants/{tenant_id}/intake/fax/{vendor}` (the same
pattern as the portal logins in `integrations/dme/logins.py`). The value is JSON:

- eFax: `{"client_id": "...", "client_secret": "...", "user_id": "..."}`
- Faxage: `{"username": "...", "company": "...", "password": "..."}`

Never kept in tenant tables, never logged, never shown. `put` is for staff tooling and
tests; nothing in a request path writes it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal, cast
from uuid import UUID

import structlog

from connect.platform.secrets.store import SecretNotFound, SecretStore

_log = structlog.get_logger()

FaxVendor = Literal["efax", "faxage"]
FAX_VENDORS: tuple[FaxVendor, ...] = ("efax", "faxage")


@dataclass(frozen=True, slots=True)
class EfaxAccount:
    client_id: str
    client_secret: str = field(repr=False)
    user_id: str = ""

    @property
    def complete(self) -> bool:
        return bool(self.client_id.strip() and self.client_secret and self.user_id.strip())


@dataclass(frozen=True, slots=True)
class FaxageAccount:
    username: str
    company: str
    password: str = field(repr=False)

    @property
    def complete(self) -> bool:
        return bool(self.username.strip() and self.company.strip() and self.password)


def fax_secret_name(tenant_id: UUID, vendor: FaxVendor) -> str:
    return f"tenants/{tenant_id}/intake/fax/{vendor}"


class SecretStoreFaxAccounts:
    def __init__(self, store: SecretStore) -> None:
        self._store = store

    def _read(self, tenant_id: UUID, vendor: FaxVendor) -> dict[str, Any] | None:
        try:
            raw = self._store.get(fax_secret_name(tenant_id, vendor))
        except SecretNotFound:
            return None
        try:
            found = json.loads(raw)
        except ValueError:
            _log.warning("fax_account.unreadable", vendor=vendor)
            return None
        if not isinstance(found, dict):
            _log.warning("fax_account.unreadable", vendor=vendor)
            return None
        return cast(dict[str, Any], found)

    def efax(self, tenant_id: UUID) -> EfaxAccount | None:
        values = self._read(tenant_id, "efax")
        if values is None:
            return None
        return EfaxAccount(
            client_id=str(values.get("client_id", "")),
            client_secret=str(values.get("client_secret", "")),
            user_id=str(values.get("user_id", "")),
        )

    def faxage(self, tenant_id: UUID) -> FaxageAccount | None:
        values = self._read(tenant_id, "faxage")
        if values is None:
            return None
        return FaxageAccount(
            username=str(values.get("username", "")),
            company=str(values.get("company", "")),
            password=str(values.get("password", "")),
        )

    def has(self, tenant_id: UUID, vendor: FaxVendor) -> bool:
        found = self.efax(tenant_id) if vendor == "efax" else self.faxage(tenant_id)
        return found is not None and found.complete

    def put(self, tenant_id: UUID, account: EfaxAccount | FaxageAccount) -> None:
        if isinstance(account, EfaxAccount):
            vendor: FaxVendor = "efax"
            value = {
                "client_id": account.client_id,
                "client_secret": account.client_secret,
                "user_id": account.user_id,
            }
        else:
            vendor = "faxage"
            value = {
                "username": account.username,
                "company": account.company,
                "password": account.password,
            }
        self._store.put(fax_secret_name(tenant_id, vendor), json.dumps(value))
