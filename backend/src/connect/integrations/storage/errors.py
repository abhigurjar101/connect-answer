"""Errors and key rules shared by the object storage adapters.

Every adapter raises these, so callers (and the shared contract tests) do not depend on a
vendor's exception types.
"""

import re

from connect.platform.common.errors import NotFoundError, ServiceUnavailableError

_MAX_KEY_LENGTH = 1024
_KEY_CHARACTERS = re.compile(r"^[A-Za-z0-9!_.*'()/=+-]+$")


class ObjectNotFound(NotFoundError):
    """No object is stored under the key."""

    code = "object_not_found"


class ObjectStoreUnavailable(ServiceUnavailableError):
    """The store could not be reached, refused the request, or timed out."""

    code = "object_store_unavailable"


def validate_key(key: str) -> str:
    """Return the key when it is a safe relative path, otherwise raise `ValueError`.

    Keys look like ``{tenant_key}/{area}/{id}``. The tenant prefix itself is the caller's
    rule (ADR-011); this only refuses keys that could escape a prefix or a directory.
    """
    if not key or len(key) > _MAX_KEY_LENGTH:
        raise ValueError("object key must be 1 to 1024 characters")
    if not _KEY_CHARACTERS.match(key):
        raise ValueError("object key holds a character that is not allowed")
    if key.startswith("/") or key.endswith("/"):
        raise ValueError("object key must not start or end with '/'")
    if any(part in {"", ".", ".."} for part in key.split("/")):
        raise ValueError("object key must not hold empty, '.' or '..' segments")
    return key


def validate_prefix(prefix: str) -> str:
    """A listing prefix: empty, or a key that may end with '/'."""
    if prefix == "":
        return prefix
    validate_key(prefix.removesuffix("/"))
    return prefix
