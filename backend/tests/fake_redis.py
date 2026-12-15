"""An in-memory stand-in for the Valkey commands the cache client uses, for tests."""

import asyncio
from collections.abc import Mapping
from typing import Any

from redis.exceptions import ConnectionError as RedisConnectionError


class FakeRedis:
    """In-memory stand-in for the core commands. TTLs are recorded, not enforced."""

    def __init__(self) -> None:
        self.strings: dict[str, bytes] = {}
        self.hashes: dict[str, dict[bytes, bytes]] = {}
        self.zsets: dict[str, dict[str, float]] = {}
        self.ttls: dict[str, int] = {}
        self.published: list[tuple[str, bytes]] = []
        self.down = False
        self.slow = False
        self.closed = False

    async def _check(self) -> None:
        if self.slow:
            await asyncio.sleep(10)
        if self.down:
            raise RedisConnectionError("connection refused")

    def _all_keys(self) -> set[str]:
        return set(self.strings) | set(self.hashes) | set(self.zsets)

    async def get(self, name: str) -> bytes | None:
        await self._check()
        return self.strings.get(name)

    async def set(self, name: str, value: bytes, **kwargs: Any) -> bool | None:
        await self._check()
        if kwargs.get("nx") and name in self.strings:
            return None
        self.strings[name] = value
        if kwargs.get("ex") is not None:
            self.ttls[name] = int(kwargs["ex"])
        return True

    async def delete(self, *names: str) -> int:
        await self._check()
        removed = 0
        for name in names:
            for store in (self.strings, self.hashes, self.zsets):
                if name in store:
                    del store[name]
                    removed += 1
        return removed

    async def exists(self, *names: str) -> int:
        await self._check()
        return sum(1 for name in names if name in self._all_keys())

    async def expire(self, name: str, time: int) -> bool:
        await self._check()
        if name not in self._all_keys():
            return False
        self.ttls[name] = time
        return True

    async def ttl(self, name: str) -> int:
        await self._check()
        return self.ttls.get(name, -2 if name not in self._all_keys() else -1)

    async def incrby(self, name: str, amount: int) -> int:
        await self._check()
        value = int(self.strings.get(name, b"0")) + amount
        self.strings[name] = str(value).encode()
        return value

    async def hget(self, name: str, key: str) -> bytes | None:
        await self._check()
        return self.hashes.get(name, {}).get(key.encode())

    async def hset(self, name: str, *, mapping: Mapping[str, bytes]) -> int:
        await self._check()
        target = self.hashes.setdefault(name, {})
        added = sum(1 for field in mapping if field.encode() not in target)
        target.update({field.encode(): value for field, value in mapping.items()})
        return added

    async def hgetall(self, name: str) -> dict[bytes, bytes]:
        await self._check()
        return dict(self.hashes.get(name, {}))

    async def hdel(self, name: str, *keys: str) -> int:
        await self._check()
        target = self.hashes.get(name, {})
        return sum(1 for key in keys if target.pop(key.encode(), None) is not None)

    async def zadd(self, name: str, mapping: Mapping[str, float]) -> int:
        await self._check()
        target = self.zsets.setdefault(name, {})
        added = sum(1 for member in mapping if member not in target)
        target.update(mapping)
        return added

    async def zrangebyscore(self, name: str, min: float, max: float) -> list[bytes]:
        await self._check()
        members = sorted(self.zsets.get(name, {}).items(), key=lambda item: item[1])
        return [member.encode() for member, score in members if min <= score <= max]

    async def zrem(self, name: str, *values: str) -> int:
        await self._check()
        target = self.zsets.get(name, {})
        return sum(1 for value in values if target.pop(value, None) is not None)

    async def publish(self, channel: str, message: bytes) -> int:
        await self._check()
        self.published.append((channel, message))
        return 1

    async def ping(self) -> bool:
        await self._check()
        return True

    async def aclose(self) -> None:
        self.closed = True
