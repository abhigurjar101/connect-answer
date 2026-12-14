"""C0391 and C0408 host wiring without a database or a network: where release snapshots
go, and when a weekly job may fetch a source whose terms must be accepted."""

from __future__ import annotations

from typing import Any

from connect.composition.knowledge.wiring import BlobSnapshots, jobs_may_fetch, snapshot_store
from connect.platform.config.settings import Settings


def _settings(**values: Any) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def test_snapshots_go_to_blob_storage_when_the_account_is_named() -> None:
    named = snapshot_store(
        _settings(
            env="dev",
            knowledge_snapshot_account_url="https://example.blob.core.windows.net",
        )
    )
    assert isinstance(named, BlobSnapshots)
    assert snapshot_store(_settings(env="dev")) is None


async def test_jobs_fetch_unless_the_terms_switch_is_on() -> None:
    assert await jobs_may_fetch(_settings(env="dev"), "cms_lcd")
    on = _settings(env="dev", knowledge_jobs_require_terms=True)
    assert await jobs_may_fetch(on, "cms_hcpcs")  # no terms to accept: never asks
    assert await jobs_may_fetch(on, "not_a_source")
