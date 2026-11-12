"""Tenant-filtered retrieval over the Brain. The Brain module owns the documents."""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class Citation:
    document_id: UUID
    snippet: str


class BrainSearch(Protocol):
    def search(self, *, tenant_id: UUID, query: str, limit: int) -> list[Citation]: ...
