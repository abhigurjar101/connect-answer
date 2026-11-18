"""Deployable processes (blueprint 08 §1). Importing any host registers the adapters the
platform layer cannot import itself, such as the Key Vault secret store."""

from connect.integrations.secrets.azure_key_vault import KeyVaultSecretStore
from connect.platform.persistence.databases import register_vault_store

register_vault_store(lambda settings: KeyVaultSecretStore(settings.key_vault_url))
