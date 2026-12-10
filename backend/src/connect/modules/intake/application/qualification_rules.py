"""Medicare's LCDs beside the qualification rules: the reference, the "Medicare changed"
flags, and the drafted base rule sets a person can add.

- `overview`: the LCDs loaded, each base rule set that cites one with whether Medicare's
  version is newer than the one it cites, and which drafted base rule sets are offered.
- `add_medicare_drafts`: a person adds the drafted base rule sets as DRAFTS of their
  organization. It is idempotent: a drafted set whose LCD a base rule set of the
  organization already cites (in any state) is not added again, unless none of those has
  the newer edition (the documents for each order type, 1 December 2026): then the newer
  edition is added once, as a new draft version of the drafted set's scope. An approved
  version is never changed. Nothing is approved here.
- `refresh`: what the loader does for one organization: it keeps the LCDs it found
  (the equipment ones, and any a rule set cites) and says which approved base rule sets now
  cite an older version. It changes no rule set.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.ports import Rules, Store
from connect.modules.intake.domain.lcd import (
    Lcd,
    LcdCitation,
    citation_of,
    clean_lcd,
    clean_lcd_id,
    newest,
    review_reason,
)
from connect.modules.intake.domain.lcd_seeds import (
    SEED_EDITION,
    SEED_LCDS,
    SEED_NOTICE,
    SEEDS,
    Seed,
    edition_of,
)
from connect.modules.intake.domain.rules import (
    ITEM_CODE,
    KIND_OF_SOURCE,
    RULES_OWNER,
    rule_body,
    tree_of,
)
from connect.modules.rules.domain.rules import Actor as RuleActor
from connect.modules.rules.domain.rules import RuleSet as SharedRuleSet
from connect.platform.common.errors import NotFoundError, PermissionDeniedError, ValidationError
from connect.platform.common.time import utcnow

BASE_KIND = KIND_OF_SOURCE["medicare"]
PAGE = 200


@dataclass(frozen=True, slots=True)
class Flag:
    """An approved base rule set whose LCD Medicare has changed since it was written."""

    rule_set_id: UUID
    lcd_id: str
    cited: int | None
    current: int | None
    reason: str


@dataclass(frozen=True, slots=True)
class Offered:
    """A drafted base rule set, and whether this organization has it already."""

    seed: Seed
    added: bool
    newer: bool = False
    """True when the organization has the set, but no version of it with the newer edition
    of the draft: adding the drafts again adds it as a new draft version."""


@dataclass(frozen=True, slots=True)
class MedicareView:
    lcds: tuple[Lcd, ...]
    flags: tuple[Flag, ...]
    offered: tuple[Offered, ...]
    loaded_at: datetime | None


@dataclass(frozen=True, slots=True)
class Refreshed:
    kept: int
    """LCDs kept for the organization."""
    newer: int
    """Of those, how many are a newer version than was kept before."""
    flagged: tuple[Flag, ...]


def flags_of(sets: Sequence[SharedRuleSet], lcds: Sequence[Lcd]) -> tuple[Flag, ...]:
    """The approved base rule sets citing an LCD whose loaded version is newer."""
    by_id = {lcd.lcd_id: lcd for lcd in lcds}
    found: list[Flag] = []
    for rule_set in sets:
        if rule_set.kind != BASE_KIND or rule_set.state != "approved":
            continue
        try:
            citation = citation_of(rule_set.body.get("lcd"))
        except ValidationError:
            continue
        if citation is None:
            continue
        reference = by_id.get(citation.id)
        reason = review_reason(reference, citation)
        if reason and reference is not None:
            found.append(
                Flag(rule_set.id, citation.id, citation.version, reference.version, reason)
            )
    return tuple(found)


def cited_lcds(sets: Sequence[SharedRuleSet]) -> set[str]:
    """Every LCD id a base rule set cites, in any state."""
    found: set[str] = set()
    for rule_set in sets:
        if rule_set.kind != BASE_KIND:
            continue
        try:
            citation = citation_of(rule_set.body.get("lcd"))
        except ValidationError:
            continue
        if citation is not None:
            found.add(citation.id)
    return found


def editions(sets: Sequence[SharedRuleSet]) -> dict[str, int]:
    """The newest drafted edition each LCD's base rule sets hold, in any state, by LCD id."""
    found: dict[str, int] = {}
    for rule_set in sets:
        if rule_set.kind != BASE_KIND:
            continue
        try:
            citation = citation_of(rule_set.body.get("lcd"))
        except ValidationError:
            continue
        try:
            edition = edition_of(tree_of(rule_set.body))
        except ValidationError:
            edition = 1
        if citation is not None:
            found[citation.id] = max(found.get(citation.id, 0), edition)
    return found


def seed_body(seed: Seed, reference: Lcd | None) -> dict[str, object]:
    """A drafted set's body. The LCD version is the loaded reference's, when there is one;
    otherwise it stays empty: it is never guessed."""
    citation = seed.lcd
    if reference is not None:
        citation = LcdCitation(citation.id, reference.version, reference.title or citation.title)
    return rule_body(seed.root, codes=seed.codes, lcd=citation, notice=SEED_NOTICE)


class QualificationRules:
    def __init__(self, store: Store, rules: Rules, *, now: Callable[[], datetime] = utcnow) -> None:
        self._store = store
        self._rules = rules
        self._now = now

    async def _base_sets(self, tenant_id: UUID) -> list[SharedRuleSet]:
        found: list[SharedRuleSet] = []
        offset = 0
        while True:
            page, total = await self._rules.page(
                tenant_id, owner=RULES_OWNER, kind=BASE_KIND, limit=PAGE, offset=offset
            )
            found.extend(page)
            offset += len(page)
            if not page or offset >= total:
                return found

    async def overview(self, tenant_id: UUID) -> MedicareView:
        lcds = await self._store.lcd_references(tenant_id)
        sets = await self._base_sets(tenant_id)
        cited = editions(sets)
        loaded = [lcd.loaded_at for lcd in lcds if lcd.loaded_at is not None]
        return MedicareView(
            lcds=tuple(lcds),
            flags=flags_of(sets, lcds),
            offered=tuple(
                Offered(
                    seed,
                    seed.lcd.id in cited,
                    0 < cited.get(seed.lcd.id, 0) < SEED_EDITION,
                )
                for seed in SEEDS
            ),
            loaded_at=max(loaded) if loaded else None,
        )

    async def lcd(self, tenant_id: UUID, lcd_id: str) -> Lcd:
        wanted = clean_lcd_id(lcd_id)
        found = next(
            (lcd for lcd in await self._store.lcd_references(tenant_id) if lcd.lcd_id == wanted),
            None,
        )
        if found is None:
            raise NotFoundError("that LCD is not loaded")
        return found

    async def add_medicare_drafts(self, tenant_id: UUID, actor: Actor) -> list[SharedRuleSet]:
        """Add each drafted base rule set this organization does not have yet, as a draft,
        and the newer edition of each it has only an older edition of, as a new draft
        version. Only an owner or admin may; the drafts wait for a person to approve them.
        Nothing already there is changed."""
        if not actor.administrator:
            raise PermissionDeniedError("only an owner or admin can add the Medicare drafts")
        sets = await self._base_sets(tenant_id)
        cited = editions(sets)
        references = {lcd.lcd_id: lcd for lcd in await self._store.lcd_references(tenant_id)}
        added: list[SharedRuleSet] = []
        for seed in SEEDS:
            if cited.get(seed.lcd.id, 0) >= SEED_EDITION:
                continue
            added.append(
                await self._rules.draft(
                    tenant_id,
                    RuleActor.person(actor.user_id),
                    RULES_OWNER,
                    BASE_KIND,
                    {ITEM_CODE: seed.hcpcs},
                    seed_body(seed, references.get(seed.lcd.id)),
                    name=f"{seed.name} ({seed.lcd.id})",
                    note=SEED_NOTICE,
                )
            )
        return added

    async def refresh(self, tenant_id: UUID, found: Sequence[Lcd]) -> Refreshed:
        """Keep the LCDs a load found that matter here: those for equipment and supplies,
        and any a base rule set or a drafted one cites. Approved rule sets are not changed;
        the ones citing an older version are returned, to be flagged."""
        sets = await self._base_sets(tenant_id)
        wanted = cited_lcds(sets) | SEED_LCDS
        now = self._now()
        before = {lcd.lcd_id: lcd for lcd in await self._store.lcd_references(tenant_id)}
        kept: list[Lcd] = []
        newer = 0
        readable: list[Lcd] = []
        for item in found:
            try:
                readable.append(clean_lcd(item))
            except ValidationError:
                # An id that is not an LCD id (a row the mapping misread): left out.
                continue
        for lcd in newest([item for item in readable if item.lcd_id]).values():
            if not (lcd.covers_equipment() or lcd.lcd_id in wanted):
                continue
            old = before.get(lcd.lcd_id)
            if old is not None and (lcd.version or 0) < (old.version or 0):
                # An older file than the one already loaded: keep what is there.
                continue
            if old is not None and (lcd.version or 0) > (old.version or 0):
                newer += 1
            kept.append(replace(lcd, loaded_at=now))
        await self._store.save_lcd_references(tenant_id, kept)
        lcds = list({**before, **{lcd.lcd_id: lcd for lcd in kept}}.values())
        return Refreshed(len(kept), newer, flags_of(sets, lcds))
