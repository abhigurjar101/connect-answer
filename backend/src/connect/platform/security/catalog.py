"""What an organization's own people may do: the tenant permission catalog (blueprint 09 §1).

Features group functionalities; a route asks for one functionality at a level. Grants come
from the person's role (`role_permission`) and from the person (`user_permission`), at
level 0 deny, 1 read or 2 write. A deny anywhere wins; otherwise the highest grant counts;
no grant at all is a deny.

The catalog is defined here, in code, and the fleet runner copies it into every tenant
database (`auth_feature`, `auth_functionality`). Each system role's defaults are written
once; an organization's later changes to them are kept. The defaults match what each role
could do before the catalog existed, so turning the checks on changes nobody's access.

Staff are not in this catalog. Their permissions are Entra app roles (`permissions.py`).
"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import IntEnum


class Level(IntEnum):
    DENY = 0
    READ = 1
    WRITE = 2


@dataclass(frozen=True, slots=True)
class Functionality:
    code: str
    name: str


@dataclass(frozen=True, slots=True)
class Feature:
    code: str
    module: str
    name: str
    functionalities: tuple[Functionality, ...]


ORGANIZATION_SETUP = "organization.setup"
ORGANIZATION_PEOPLE = "organization.people"

FEATURES: tuple[Feature, ...] = (
    Feature(
        code="organization",
        module="tenants",
        name="Organization",
        functionalities=(
            Functionality(
                ORGANIZATION_SETUP, "Setup checklist, business profile, branches and go-live"
            ),
            Functionality(ORGANIZATION_PEOPLE, "People, their roles and invitations"),
        ),
    ),
)

FUNCTIONALITIES: frozenset[str] = frozenset(
    item.code for feature in FEATURES for item in feature.functionalities
)

# What each system role starts with. Every role names every functionality, so a missing
# entry can never be mistaken for a grant.
ROLE_DEFAULTS: dict[str, dict[str, Level]] = {
    "owner": {ORGANIZATION_SETUP: Level.WRITE, ORGANIZATION_PEOPLE: Level.WRITE},
    "admin": {ORGANIZATION_SETUP: Level.WRITE, ORGANIZATION_PEOPLE: Level.WRITE},
    "member": {ORGANIZATION_SETUP: Level.READ, ORGANIZATION_PEOPLE: Level.DENY},
}


def effective_level(grants: Iterable[int]) -> Level:
    """Deny wins; otherwise the highest grant; nothing granted is a deny."""
    found = [Level(value) for value in grants]
    if not found or Level.DENY in found:
        return Level.DENY
    return max(found)
