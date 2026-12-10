"""The policy-to-rule assistant: propose policy checks from an approved policy, let a person
revise them, run them over the golden cases, and send them to `rules` as a draft for the
organization's own approver.

Only an approved policy is read: a published release of the library, or the organization's
own source once approved. Every requirement quotes the policy word for word; one whose quote
is not in the text is left out and listed. A proposal goes to `rules` only after a regression
run in which every golden case gave the verdict expected, and there it waits for a person
holding `rules.approve`. Nothing here makes a rule apply.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Literal
from uuid import UUID, uuid4

import structlog

from connect.modules.knowledge.application.ports import (
    KindDrafts,
    LibraryStore,
    OrgStore,
    PolicyReader,
    RuleDrafts,
    SourceDrafter,
)
from connect.modules.knowledge.domain.policy_rules import (
    VERDICTS,
    GoldenCase,
    PolicyOrigin,
    Requirement,
    cases_for,
    clean_facts,
    clean_scope,
    policy_body,
    quote_found,
    regression,
    requirement_of,
    unquoted,
)
from connect.modules.knowledge.domain.sources import (
    Proposal,
    discarded,
    revise,
    submitted,
    tested,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.time import utcnow

log = structlog.get_logger()

MAX_PAGE = 200
MAX_DRAFTS = 10
"""Custom checks one policy drafts at most (wave 3)."""

DraftWhat = Literal["routing", "custom"]


@dataclass(frozen=True, slots=True)
class PolicyDraft:
    """What the assistant drafted from a policy for another kind (wave 3): the drafts kept
    in `rules` for the approver, and what was left out and why."""

    what: str
    rule_set_ids: tuple[UUID, ...]
    kept: int
    dropped: tuple[str, ...]
    drafter: str


class PolicyRuleAssistant:
    def __init__(
        self,
        store: OrgStore,
        *,
        library: LibraryStore | None = None,
        reader: PolicyReader | None = None,
        rules: RuleDrafts | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
        drafter: SourceDrafter | None = None,
        kinds: KindDrafts | None = None,
    ) -> None:
        self._store = store
        # Wave 3: routing rows and custom checks drafted from a policy. None: not set up.
        self._drafter = drafter
        self._kinds = kinds
        self._library = library
        self._reader = reader
        self._rules = rules
        self._now = now
        self._new_id = new_id

    # ---- reading -----------------------------------------------------------------------

    async def page(
        self, tenant_id: UUID, *, state: str = "", limit: int = 50, offset: int = 0
    ) -> tuple[list[Proposal], int]:
        return await self._store.proposals(
            tenant_id,
            state=state.strip(),
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def existing(self, tenant_id: UUID, proposal_id: UUID) -> Proposal:
        found = await self._store.proposal(tenant_id, proposal_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that proposal is not in your records")
        return found

    # ---- the policy's text -------------------------------------------------------------

    async def _library_policy(self, release_id: UUID, item_key: str) -> tuple[PolicyOrigin, str]:
        if self._library is None:
            raise ServiceUnavailableError("the library is not set up here")
        release = await self._library.release(release_id)
        if release is None:
            raise NotFoundError("that release is not in the library")
        if release.state != "published":
            raise ConflictError("only a published (approved) policy is read")
        item = await self._library.item(release_id, item_key)
        if item is None:
            raise NotFoundError("that policy is not in the release")
        if not item.text.strip():
            raise ValidationError("that row holds no policy text to read")
        origin = PolicyOrigin(
            kind="library",
            ref=f"{release.id}:{item.key}",
            title=(item.title or item.key)[:300],
            version=release.version,
        )
        return origin, item.text

    async def _org_policy(self, tenant_id: UUID, source_id: UUID) -> tuple[PolicyOrigin, str]:
        source = await self._store.source(tenant_id, source_id)
        if source is None or source.tenant_id != tenant_id:
            raise NotFoundError("that source is not in your registry")
        if source.review_status != "approved":
            raise ConflictError("only an approved source is read: approve it first")
        origin = PolicyOrigin(
            kind="organization", ref=str(source.id), title=source.title, version=str(source.version)
        )
        return origin, source.text

    async def _text_of(self, tenant_id: UUID, origin: PolicyOrigin) -> str:
        if origin.kind == "library":
            release_id, _, key = origin.ref.partition(":")
            return (await self._library_policy(UUID(release_id), key))[1]
        source = await self._store.source(tenant_id, UUID(origin.ref))
        if source is None:
            raise NotFoundError("the source of this proposal is no longer in your registry")
        return source.text

    # ---- proposing ---------------------------------------------------------------------

    async def propose_from_library(
        self,
        tenant_id: UUID,
        by: UUID,
        release_id: UUID,
        item_key: str,
        scope: Mapping[str, object],
    ) -> Proposal:
        origin, text = await self._library_policy(release_id, item_key)
        return await self._propose(tenant_id, by, origin, text, clean_scope(scope))

    async def propose_from_source(
        self, tenant_id: UUID, by: UUID, source_id: UUID, scope: Mapping[str, object]
    ) -> Proposal:
        origin, text = await self._org_policy(tenant_id, source_id)
        source = await self._store.source(tenant_id, source_id)
        chosen = dict(scope)
        if source is not None:
            hcpcs = source.scope.get("hcpcs", ())
            chosen.setdefault("hcpcs", hcpcs[0] if len(hcpcs) == 1 else "")
            chosen.setdefault("payer_id", source.payer)
            chosen.setdefault("jurisdiction", source.jurisdiction)
        return await self._propose(tenant_id, by, origin, text, clean_scope(chosen))

    async def _propose(
        self,
        tenant_id: UUID,
        by: UUID,
        origin: PolicyOrigin,
        text: str,
        scope: Mapping[str, str],
    ) -> Proposal:
        if self._reader is None:
            raise ServiceUnavailableError("the AI model that reads policies is not set up here")
        raw = await self._reader.read(origin.title, text)
        kept: list[Requirement] = []
        dropped: list[str] = []
        for index, entry in enumerate(raw):
            try:
                found = requirement_of(entry, index)
            except ValidationError as error:
                dropped.append(f"not usable: {error.message}"[:300])
                continue
            if any(r.key == found.key for r in kept):
                found = replace(found, key=f"r{index + 1}")
            kept.append(found)
        missing = set(unquoted(kept, text))
        dropped += [f"quote not in the policy: {r.label}"[:300] for r in kept if r.key in missing]
        kept = [r for r in kept if r.key not in missing]
        if not kept:
            raise ValidationError(
                "the reader found no requirement it could quote from the policy; nothing was kept"
            )
        now = self._now()
        proposal = Proposal(
            id=self._new_id(),
            tenant_id=tenant_id,
            origin=origin,
            scope=dict(scope),
            requirements=tuple(kept),
            state="draft",
            reader=self._reader.kind,
            created_at=now,
            created_by=by,
            updated_at=now,
            dropped=tuple(dropped[:100]),
            name=f"Checks from {origin.title}"[:200],
        )
        await self._store.add_proposal(proposal)
        log.info(
            "knowledge.rules_proposed",
            tenant_id=str(tenant_id),
            proposal_id=str(proposal.id),
            kept=len(kept),
            dropped=len(dropped),
        )
        return proposal

    async def draft_other(
        self,
        tenant_id: UUID,
        what: DraftWhat,
        *,
        source_id: UUID | None = None,
        release_id: UUID | None = None,
        item_key: str = "",
        scope: Mapping[str, object] | None = None,
    ) -> PolicyDraft:
        """From an approved policy, claim routing rows (one draft of the matrix) or custom
        checks (one draft each), for the organization's approver in `rules`. Each entry
        must quote the policy word for word; one that does not is left out and listed.
        Nothing applies until a person approves it (wave 3)."""
        if self._drafter is None or self._kinds is None:
            raise ServiceUnavailableError("drafting routing and checks is not set up here")
        if source_id is not None:
            origin, text = await self._org_policy(tenant_id, source_id)
        elif release_id is not None and item_key:
            origin, text = await self._library_policy(release_id, item_key)
        else:
            raise ValidationError("name the policy to read")
        chosen = clean_scope(scope or {})
        dropped: list[str] = []
        note = f"Drafted by the knowledge assistant from {origin.title} (version {origin.version})"
        if what == "routing":
            rows: list[dict[str, Any]] = []
            for entry in await self._drafter.routing_rows(
                origin.title, text, chosen.get("payer_id", "")
            ):
                quote = str(entry.get("quote") or "")
                if not quote_found(text, quote):
                    dropped.append(f"quote not in the policy: {quote[:120]}")
                    continue
                row = {k: v for k, v in entry.items() if k != "quote"}
                row["reason"] = f"{row.get('reason') or ''} Policy: {quote}".strip()[:500]
                rows.append(row)
            if not rows:
                raise ValidationError(
                    "the assistant found no routing it could quote from the policy; nothing was"
                    " kept"
                )
            made = await self._kinds.propose_routing(tenant_id, rows, note=note)
            return PolicyDraft(what, (made,), len(rows), tuple(dropped), self._drafter.kind)
        made_ids: list[UUID] = []
        check_scope = {k: v for k, v in chosen.items() if k in ("payer_id", "hcpcs")}
        for entry in (await self._drafter.custom_checks(origin.title, text))[:MAX_DRAFTS]:
            quote = str(entry.get("quote") or "")
            body: object = entry.get("body")
            if not quote_found(text, quote) or not isinstance(body, Mapping):
                dropped.append(f"quote not in the policy: {quote[:120]}")
                continue
            drafted: dict[str, Any] = dict(body)  # pyright: ignore[reportUnknownArgumentType]
            drafted["description"] = f"Needs your review. Policy: {quote}"[:1000]
            try:
                made_ids.append(
                    await self._kinds.propose_custom(tenant_id, drafted, check_scope, note=note)
                )
            except ValidationError as problem:
                dropped.append(f"not usable: {problem.message}"[:300])
        if not made_ids:
            raise ValidationError(
                "the assistant found no check it could write from the policy; nothing was kept"
            )
        return PolicyDraft(what, tuple(made_ids), len(made_ids), tuple(dropped), self._drafter.kind)

    async def revise(
        self,
        tenant_id: UUID,
        proposal_id: UUID,
        requirements: Sequence[Mapping[str, Any]],
        scope: Mapping[str, object],
        *,
        name: str = "",
    ) -> Proposal:
        """A person changes the requirements or scope. Every quote must still be the
        policy's own words."""
        found = await self.existing(tenant_id, proposal_id)
        parsed = [requirement_of(entry, index) for index, entry in enumerate(requirements)]
        if not parsed:
            raise ValidationError("keep at least one requirement, or discard the proposal")
        keys = [r.key for r in parsed]
        if len(set(keys)) != len(keys):
            raise ValidationError("two requirements have the same key")
        text = await self._text_of(tenant_id, found.origin)
        missing = unquoted(parsed, text)
        if missing:
            raise ValidationError(
                "these quotes are not the policy's own words: " + ", ".join(missing)
            )
        updated = revise(found, tuple(parsed), clean_scope(scope), at=self._now(), name=name)
        await self._store.save_proposal(updated)
        return updated

    async def run_regression(self, tenant_id: UUID, proposal_id: UUID) -> Proposal:
        found = await self.existing(tenant_id, proposal_id)
        chosen = cases_for(await self._store.cases(tenant_id), found.scope)
        run = regression(found.requirements, chosen, self._now())
        updated = tested(found, run)
        await self._store.save_proposal(updated)
        return updated

    async def submit(self, tenant_id: UUID, by: UUID, proposal_id: UUID) -> Proposal:
        """Send to `rules` as a draft proposed by the knowledge assistant. A person approves
        it there."""
        found = await self.existing(tenant_id, proposal_id)
        if self._rules is None:
            raise ServiceUnavailableError("rules are not set up here")
        if found.regression is None or found.state != "tested" or not found.regression.passed:
            submitted(found, uuid4(), by=by, at=self._now())  # raises with the reason
        body = policy_body(found.origin, found.requirements)
        rule_set_id = await self._rules.propose(
            tenant_id,
            found.scope,
            body,
            name=found.name or f"Checks from {found.origin.title}",
            note=(
                f"Proposed from {found.origin.title} (version {found.origin.version}); "
                f"{len(found.regression.results) if found.regression else 0} golden cases passed."
            ),
        )
        updated = submitted(found, rule_set_id, by=by, at=self._now())
        await self._store.save_proposal(updated)
        return updated

    async def discard(self, tenant_id: UUID, proposal_id: UUID) -> Proposal:
        updated = discarded(await self.existing(tenant_id, proposal_id), at=self._now())
        await self._store.save_proposal(updated)
        return updated

    # ---- golden cases ------------------------------------------------------------------

    async def cases(self, tenant_id: UUID) -> list[GoldenCase]:
        return await self._store.cases(tenant_id)

    @staticmethod
    def _checked(name: str, expected: str) -> str:
        clean = " ".join(name.split())[:200]
        if not clean:
            raise ValidationError("give the case a name")
        if expected not in VERDICTS:
            raise ValidationError("the verdict expected is pass, fail or review")
        return clean

    async def add_case(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        name: str,
        facts: Mapping[str, object],
        expected: str,
        hcpcs: str = "",
        payer: str = "",
        note: str = "",
    ) -> GoldenCase:
        case = GoldenCase(
            id=self._new_id(),
            tenant_id=tenant_id,
            name=self._checked(name, expected),
            facts=clean_facts(facts),
            expected=expected,  # type: ignore[arg-type]
            created_at=self._now(),
            created_by=by,
            hcpcs=hcpcs.strip().upper()[:5],
            payer=payer.strip()[:100],
            note=" ".join(note.split())[:500],
        )
        await self._store.add_case(case)
        return case

    async def change_case(
        self,
        tenant_id: UUID,
        case_id: UUID,
        *,
        name: str,
        facts: Mapping[str, object],
        expected: str,
        hcpcs: str = "",
        payer: str = "",
        active: bool = True,
        note: str = "",
    ) -> GoldenCase:
        found = await self._store.case(tenant_id, case_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that golden case is not in your records")
        changed = replace(
            found,
            name=self._checked(name, expected),
            facts=clean_facts(facts),
            expected=expected,  # type: ignore[arg-type]
            hcpcs=hcpcs.strip().upper()[:5],
            payer=payer.strip()[:100],
            active=active,
            note=" ".join(note.split())[:500],
        )
        await self._store.save_case(changed)
        return changed
