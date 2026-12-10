"""Encrypting stored secrets and signing short tokens.

A client's Google client secret and refresh token are kept in the database, so they are
encrypted first. The key is not in the database: it comes from `CONNECT_SECRET_KEY`.

`CONNECT_SECRET_KEY` holds one Fernet key, or several separated by commas, newest first.
New data is encrypted with the first; any of them can open old data. To change the key,
put the new one in front, deploy, then drop the old one once nothing needs it.

The same key signs tokens (the state of a Google sign-in, an unsubscribe link). A signing
key is derived for each purpose, so a signature made for one purpose never verifies for
another.
"""

from __future__ import annotations

import base64
import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from connect.platform.common.errors import ServiceUnavailableError


class SecretError(ValueError):
    """Stored data could not be opened: the key changed, or the data was altered."""


class SecretBox:
    def __init__(self, keys: str) -> None:
        parts = [item.strip() for item in keys.split(",") if item.strip()]
        if not parts:
            raise ValueError("a secret key is needed")
        try:
            self._fernet = MultiFernet([Fernet(item.encode("ascii")) for item in parts])
        except (ValueError, UnicodeEncodeError) as exc:
            raise ValueError("CONNECT_SECRET_KEY must hold Fernet keys") from exc
        # Signing keys come from the newest key.
        self._root = base64.urlsafe_b64decode(parts[0].encode("ascii"))

    def encrypt(self, plain: str) -> str:
        return self._fernet.encrypt(plain.encode("utf-8")).decode("ascii")

    def decrypt(self, sealed: str) -> str:
        try:
            return self._fernet.decrypt(sealed.encode("ascii")).decode("utf-8")
        except (InvalidToken, UnicodeError) as exc:
            raise SecretError("stored secret could not be opened") from exc

    def sign(self, purpose: str, message: str) -> str:
        key = hmac.new(self._root, f"sign:{purpose}".encode(), hashlib.sha256).digest()
        digest = hmac.new(key, message.encode("utf-8"), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")

    def verify(self, purpose: str, message: str, signature: str) -> bool:
        # Bytes, not text: `compare_digest` refuses text that is not ASCII, and a signature
        # from a link can hold anything.
        return hmac.compare_digest(
            self.sign(purpose, message).encode("ascii"), signature.encode("utf-8", "replace")
        )


def generate_key() -> str:
    """A new key, for `CONNECT_SECRET_KEY`."""
    return Fernet.generate_key().decode("ascii")


def build_secret_box(keys: str) -> SecretBox | None:
    return SecretBox(keys) if keys.strip() else None


def require_secret_box(box: SecretBox | None) -> SecretBox:
    if box is None:
        raise ServiceUnavailableError(
            "Mailbox connections are not switched on yet. Ask your administrator to set "
            "the secret key and the public address of this server."
        )
    return box
