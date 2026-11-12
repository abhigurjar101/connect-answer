"""Event names shared by publishers and consumers."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class EventContract:
    type: str
    version: int


TENANT_CREATED = EventContract(type="tenant.created", version=1)
MEMBERSHIP_ADDED = EventContract(type="tenant.membership_added", version=1)
