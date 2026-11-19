"""The Key Vault secret store, with a fake vault: name mapping, not-found, and that hosts
register it for `CONNECT_SECRET_STORE=azure_key_vault`."""

from types import SimpleNamespace

import pytest
from azure.core.exceptions import ResourceNotFoundError

import connect.hosts  # noqa: F401  # pyright: ignore[reportUnusedImport] - registers Key Vault
from connect.integrations.secrets.azure_key_vault import KeyVaultSecretStore, vault_name
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import build_secret_store
from connect.platform.secrets.store import SecretNotFound


class _Vault:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get_secret(self, name: str) -> SimpleNamespace:
        if name not in self.values:
            raise ResourceNotFoundError("missing")
        return SimpleNamespace(value=self.values[name])

    def set_secret(self, name: str, value: str) -> None:
        self.values[name] = value

    def begin_delete_secret(self, name: str) -> None:
        if name not in self.values:
            raise ResourceNotFoundError("missing")
        del self.values[name]


def test_platform_names_become_vault_names() -> None:
    assert vault_name("tenants/acme/db/app") == "tenants--acme--db--app"
    assert vault_name("clusters/local-1/pooled") == "clusters--local-1--pooled"
    with pytest.raises(ValueError):
        vault_name("../escape")


def test_put_get_delete_and_missing() -> None:
    vault = _Vault()
    store = KeyVaultSecretStore("https://example.vault.azure.net", client=vault)
    store.put("tenants/acme/db/app", '{"user": "t_acme_app"}')
    assert vault.values == {"tenants--acme--db--app": '{"user": "t_acme_app"}'}
    assert store.get("tenants/acme/db/app") == '{"user": "t_acme_app"}'
    store.delete("tenants/acme/db/app")
    store.delete("tenants/acme/db/app")
    with pytest.raises(SecretNotFound):
        store.get("tenants/acme/db/app")


def test_hosts_register_key_vault_for_production_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    made: list[str] = []
    monkeypatch.setattr(
        "connect.integrations.secrets.azure_key_vault.SecretClient",
        lambda vault_url, credential: made.append(vault_url) or _Vault(),
    )
    monkeypatch.setattr(
        "connect.integrations.secrets.azure_key_vault.DefaultAzureCredential", lambda: object()
    )
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        env="prod",
        secret_store="azure_key_vault",
        key_vault_url="https://example.vault.azure.net",
        field_kek="keyvault:https://example.vault.azure.net/keys/connect-field-kek",
    )
    assert isinstance(build_secret_store(settings), KeyVaultSecretStore)
    assert made == ["https://example.vault.azure.net"]
