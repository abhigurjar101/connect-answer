"""Where database credentials and other per-tenant secrets live.

The control plane stores only a reference (`tenants/{key}/db/app`); the value comes from the
secret store. Locally that is a JSON file; in Azure it is Key Vault through workload identity.
"""

from connect.platform.secrets.store import LocalSecretStore, SecretNotFound, SecretStore

__all__ = ["LocalSecretStore", "SecretNotFound", "SecretStore"]
