"""Object storage on the local disk, for development and single-node tests.

File work runs in a thread so the event loop never blocks (21 §2). Writes go to a
temporary file first and are renamed into place, so a reader never sees half an object.
"""

import asyncio
import os
import tempfile
from pathlib import Path

from connect.integrations.storage.errors import (
    ObjectNotFound,
    ObjectStoreUnavailable,
    validate_key,
    validate_prefix,
)


class LocalFsObjectStore:
    """Stores each object as a file under `root`, named by its key."""

    def __init__(self, root: Path | str) -> None:
        self._root = Path(root).resolve()

    @property
    def root(self) -> Path:
        return self._root

    def _path(self, key: str) -> Path:
        path = (self._root / validate_key(key)).resolve()
        if not path.is_relative_to(self._root):
            raise ValueError("object key escapes the storage root")
        return path

    async def put(self, *, key: str, data: bytes, content_type: str) -> str:
        del content_type  # The local store keeps bytes only.
        path = self._path(key)
        await asyncio.to_thread(self._write, path, data)
        return key

    async def get(self, *, key: str) -> bytes:
        path = self._path(key)
        try:
            return await asyncio.to_thread(path.read_bytes)
        except FileNotFoundError as exc:
            raise ObjectNotFound("object not found") from exc
        except OSError as exc:
            raise ObjectStoreUnavailable("local object store read failed") from exc

    async def delete(self, *, key: str) -> None:
        path = self._path(key)
        try:
            await asyncio.to_thread(path.unlink, missing_ok=True)
        except OSError as exc:
            raise ObjectStoreUnavailable("local object store delete failed") from exc

    async def exists(self, *, key: str) -> bool:
        path = self._path(key)
        return await asyncio.to_thread(path.is_file)

    async def list_prefix(self, *, prefix: str) -> list[str]:
        """Keys that start with `prefix`, sorted."""
        validate_prefix(prefix)
        return await asyncio.to_thread(self._list, prefix)

    def _write(self, path: Path, data: bytes) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".upload-")
            try:
                with os.fdopen(handle, "wb") as stream:
                    stream.write(data)
                os.replace(temporary, path)
            except BaseException:
                Path(temporary).unlink(missing_ok=True)
                raise
        except OSError as exc:
            raise ObjectStoreUnavailable("local object store write failed") from exc

    def _list(self, prefix: str) -> list[str]:
        if not self._root.exists():
            return []
        keys: list[str] = []
        for path in self._root.rglob("*"):
            if not path.is_file() or path.name.startswith(".upload-"):
                continue
            key = path.relative_to(self._root).as_posix()
            if key.startswith(prefix):
                keys.append(key)
        return sorted(keys)
