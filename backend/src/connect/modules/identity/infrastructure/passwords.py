"""Argon2id password hashing with the library's recommended parameters."""

import secrets
from functools import cached_property

from argon2 import PasswordHasher as Argon2
from argon2.exceptions import InvalidHashError, VerificationError


class Argon2PasswordHasher:
    def __init__(self, engine: Argon2 | None = None) -> None:
        self._engine = engine or Argon2()

    def hash(self, password: str) -> str:
        return self._engine.hash(password)

    def verify(self, password_hash: str, password: str) -> bool:
        try:
            return self._engine.verify(password_hash, password)
        except (VerificationError, InvalidHashError):
            return False

    def needs_rehash(self, password_hash: str) -> bool:
        return self._engine.check_needs_rehash(password_hash)

    def burn(self, password: str) -> None:
        self.verify(self._decoy, password)

    @cached_property
    def _decoy(self) -> str:
        """A hash no password matches, made once per process."""
        return self._engine.hash(secrets.token_urlsafe(32))
