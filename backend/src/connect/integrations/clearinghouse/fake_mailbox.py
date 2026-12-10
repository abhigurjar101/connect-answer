"""A file mailbox in memory: the local fake of a clearinghouse's SFTP account.

Used on a developer's machine and in tests. Nothing leaves the process. `drop` puts a
response file in a folder as the clearinghouse would.
"""

from __future__ import annotations

from collections.abc import Sequence


class MemoryMailbox:
    """Implements `FileMailbox`."""

    def __init__(self) -> None:
        self._folders: dict[str, dict[str, bytes]] = {}

    @property
    def configured(self) -> bool:
        return True

    def put(self, *, folder: str, name: str, content: bytes) -> None:
        self._folders.setdefault(folder, {})[name] = bytes(content)

    def names(self, *, folder: str) -> Sequence[str]:
        return list(self._folders.get(folder, {}))

    def get(self, *, folder: str, name: str) -> bytes:
        try:
            return self._folders[folder][name]
        except KeyError as exc:
            raise FileNotFoundError(name) from exc

    def remove(self, *, folder: str, name: str) -> None:
        self._folders.get(folder, {}).pop(name, None)

    def drop(self, folder: str, name: str, content: str) -> None:
        """A response file arriving from the clearinghouse."""
        self.put(folder=folder, name=name, content=content.encode("utf-8"))
