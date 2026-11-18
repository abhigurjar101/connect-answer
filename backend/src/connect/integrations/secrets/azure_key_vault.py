"""Azure Key Vault behind the platform's `SecretStore` (ADR-004; blueprint 02 §5).

Pods reach the vault with workload identity (`DefaultAzureCredential`); no key or password is
configured anywhere. Key Vault names allow only letters, digits and dashes, so a platform
name like `tenants/acme/db/app` is stored as `tenants--acme--db--app`. Nothing here logs a
value.
"""

from __future__ import annotations

from typing import Any

from azure.core.exceptions import ResourceNotFoundError
from azure.identity import DefaultAzureCredential
from azure.keyvault.secrets import SecretClient

from connect.platform.secrets.store import SecretNotFound, check_name


def vault_name(name: str) -> str:
    """`tenants/acme/db/app` → `tenants--acme--db--app` (dots and underscores become `-`)."""
    cleaned = check_name(name)
    return cleaned.replace("/", "--").replace("_", "-").replace(".", "-")


class KeyVaultSecretStore:
    def __init__(self, vault_url: str, *, client: Any = None) -> None:
        self._client = client or SecretClient(
            vault_url=vault_url, credential=DefaultAzureCredential()
        )

    def get(self, name: str) -> str:
        try:
            value = self._client.get_secret(vault_name(name)).value
        except ResourceNotFoundError:
            raise SecretNotFound(name) from None
        if value is None:
            raise SecretNotFound(name)
        return str(value)

    def put(self, name: str, value: str) -> None:
        self._client.set_secret(vault_name(name), value)

    def delete(self, name: str) -> None:
        try:
            self._client.begin_delete_secret(vault_name(name))
        except ResourceNotFoundError:
            return
