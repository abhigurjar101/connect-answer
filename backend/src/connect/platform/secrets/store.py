"""The secret store port and its local, development-only implementation.

Secret names are paths such as `tenants/acme/db/app`. Values are strings. Nothing here logs
a value.
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Protocol

_NAME = re.compile(r"^[a-z0-9][a-z0-9/_.-]{0,199}$")


class SecretNotFound(LookupError):
    """No secret has this name."""


class SecretStore(Protocol):
    def get(self, name: str) -> str: ...

    def put(self, name: str, value: str) -> None: ...

    def delete(self, name: str) -> None: ...


def check_name(name: str) -> str:
    if not _NAME.match(name) or ".." in name:
        raise ValueError("a secret name is lowercase letters, digits, '/', '_', '.' and '-'")
    return name


class LocalSecretStore:
    """A JSON file of name → value. For local development only: the settings refuse it
    outside `local` and `dev`. Writes are atomic so a crash never leaves half a file."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()

    def _read(self) -> dict[str, str]:
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        found = json.loads(raw) if raw.strip() else {}
        if not isinstance(found, dict):
            raise ValueError("the local secret store is not a JSON object")
        return {str(key): str(value) for key, value in found.items()}

    def _write(self, values: dict[str, str]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_suffix(".tmp")
        temporary.write_text(json.dumps(values, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(temporary, self._path)

    def get(self, name: str) -> str:
        with self._lock:
            values = self._read()
        try:
            return values[check_name(name)]
        except KeyError:
            raise SecretNotFound(name) from None

    def put(self, name: str, value: str) -> None:
        with self._lock:
            values = self._read()
            values[check_name(name)] = value
            self._write(values)

    def delete(self, name: str) -> None:
        with self._lock:
            values = self._read()
            values.pop(check_name(name), None)
            self._write(values)


class MemorySecretStore:
    """For tests."""

    def __init__(self, values: dict[str, str] | None = None) -> None:
        self.values = dict(values or {})

    def get(self, name: str) -> str:
        try:
            return self.values[check_name(name)]
        except KeyError:
            raise SecretNotFound(name) from None

    def put(self, name: str, value: str) -> None:
        self.values[check_name(name)] = value

    def delete(self, name: str) -> None:
        self.values.pop(check_name(name), None)
