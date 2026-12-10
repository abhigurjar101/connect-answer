"""Each organization's booking-webhook secret, in the platform's secret store (t_0066).

One secret per organization, named `tenants/{tenant_id}/outreach/booking-webhook`, the
same pattern as the intake portal logins and fax accounts. Never kept in a tenant table,
never logged, and shown to a person once, when it is made.
"""

from __future__ import annotations

from uuid import UUID

from connect.platform.secrets.store import SecretNotFound, SecretStore


def booking_secret_name(tenant_id: UUID) -> str:
    return f"tenants/{tenant_id}/outreach/booking-webhook"


class SecretStoreBookingSecrets:
    def __init__(self, store: SecretStore) -> None:
        self._store = store

    def get(self, tenant_id: UUID) -> str | None:
        try:
            return self._store.get(booking_secret_name(tenant_id)) or None
        except SecretNotFound:
            return None

    def put(self, tenant_id: UUID, secret: str) -> None:
        self._store.put(booking_secret_name(tenant_id), secret)
