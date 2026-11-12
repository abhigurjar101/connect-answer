"""Authentication for staff (Entra ID), clients, and the local development bypass."""

from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal

__all__ = ["Principal", "get_principal", "get_request_settings"]
