"""Organizations and email domains: linking people to where they work, do-not-contact for
a whole organization or domain, and the address check before a first email.

A do-not-contact on an organization or a domain stops everyone there: they are held in
campaigns, skipped by the campaign pass, and left out of Sam's main sequence. Nothing is
changed on the people themselves, so lifting it lets them be emailed again (unless they
are stopped for their own reasons).

The address check asks DNS (through the `DomainCheck` port) whether a domain accepts mail,
at most once a day per domain, right before a person's first campaign email. A domain that
does not is held with that reason; one that cannot be checked holds nobody.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from connect.modules.outreach.application.audit import SamAudit
from connect.modules.outreach.application.ports import DomainCheck, DomainCheckStore, OrgStore
from connect.modules.outreach.domain.intake import FREE_MAIL
from connect.modules.outreach.domain.lead import Lead
from connect.modules.outreach.domain.orgs import Org, OrgKey, clean_domain, org_key
from connect.platform.audit import AuditLog
from connect.platform.common.errors import NotFoundError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

MAX_PEOPLE_SHOWN = 200


class OrgDesk:
    def __init__(
        self,
        *,
        orgs: OrgStore,
        clock: Callable[[], datetime] | None = None,
        audit: AuditLog | None = None,
    ) -> None:
        self._orgs = orgs
        self._clock = clock or utcnow
        self._audit = SamAudit(audit)

    async def resolve(self, tenant_id: UUID, keys: list[OrgKey]) -> dict[str, Org]:
        """The organization for each key, made when Sam does not have it yet."""
        wanted: dict[str, OrgKey] = {}
        for key in keys:
            if not key.empty:
                # The first name a file gives an organization is the one kept.
                wanted.setdefault(key.key, key)
        if not wanted:
            return {}
        found = await self._orgs.find(tenant_id, list(wanted.values()))
        missing = [key for name, key in wanted.items() if name not in found]
        if missing:
            now = self._clock()
            await self._orgs.add(
                [
                    Org(
                        id=new_id(),
                        tenant_id=tenant_id,
                        name=(key.name or key.domain)[:160],
                        name_key=key.name_key,
                        domain=key.domain,
                        do_not_contact=False,
                        created_at=now,
                        updated_at=now,
                    )
                    for key in missing
                ]
            )
            found = await self._orgs.find(tenant_id, list(wanted.values()))
        return found

    async def link(self, tenant_id: UUID, leads: list[Lead]) -> dict[UUID, Org]:
        """Link these people to their organizations. Returns each one's organization."""
        keys = {lead.id: org_key(lead.email, lead.company) for lead in leads}
        found = await self.resolve(tenant_id, list(keys.values()))
        links: dict[UUID, Org] = {
            lead_id: found[key.key] for lead_id, key in keys.items() if key.key in found
        }
        changed = {
            lead.id: links[lead.id].id
            for lead in leads
            if lead.id in links and lead.org_id != links[lead.id].id
        }
        if changed:
            await self._orgs.link(tenant_id, changed, now=self._clock())
        return links

    async def names(self, tenant_id: UUID, org_ids: list[UUID]) -> dict[UUID, str]:
        found = await self._orgs.by_ids(tenant_id, sorted(set(org_ids)))
        return {org_id: org.name for org_id, org in found.items()}

    async def blocked(self, tenant_id: UUID, leads: list[Lead]) -> dict[UUID, str]:
        """For each of these people whose organization or domain is marked do not contact,
        why, in words."""
        domains = await self._orgs.blocked_domains(tenant_id)
        orgs = await self._orgs.by_ids(
            tenant_id, sorted({lead.org_id for lead in leads if lead.org_id is not None})
        )
        found: dict[UUID, str] = {}
        for lead in leads:
            org = orgs.get(lead.org_id) if lead.org_id is not None else None
            domain = lead.email.rpartition("@")[2].lower()
            if org is not None and org.do_not_contact:
                found[lead.id] = f"{org.name} is marked do not contact."
            elif domain in domains:
                found[lead.id] = f"Everyone at {domain} is marked do not contact."
        return found

    async def blocked_keys(self, tenant_id: UUID, keys: list[OrgKey]) -> dict[str, str]:
        """The do-not-contact reason by organization key and by `domain:` key, for an
        import's rows."""
        domains = await self._orgs.blocked_domains(tenant_id)
        found: dict[str, str] = {
            f"domain:{domain}": f"Everyone at {domain} is marked do not contact."
            for domain in domains
        }
        for key, org in (await self._orgs.find(tenant_id, keys)).items():
            if org.do_not_contact:
                found[key] = f"{org.name} is marked do not contact."
        return found

    # The Organizations view

    async def list(
        self, tenant_id: UUID, *, query: str, limit: int, offset: int
    ) -> tuple[list[Org], int]:
        return (
            await self._orgs.list(tenant_id, query=query, limit=limit, offset=offset),
            await self._orgs.count(tenant_id, query=query),
        )

    async def get(self, tenant_id: UUID, org_id: UUID) -> tuple[Org, list[Lead]]:
        org = await self._orgs.get(tenant_id, org_id)
        if org is None:
            raise NotFoundError("that organization was not found")
        return org, await self._orgs.people(tenant_id, org_id, limit=MAX_PEOPLE_SHOWN)

    async def set_do_not_contact(
        self, tenant_id: UUID, org_id: UUID, *, stop: bool, by: UUID | None
    ) -> Org:
        org = await self._orgs.get(tenant_id, org_id)
        if org is None:
            raise NotFoundError("that organization was not found")
        if org.do_not_contact != stop:
            await self._orgs.set_do_not_contact(tenant_id, org_id, stop, now=self._clock())
            await self._audit(
                "org.do_not_contact",
                by=by,
                tenant_id=tenant_id,
                target_type="sales_org",
                target_id=str(org_id),
                stop=stop,
            )
        found = await self._orgs.get(tenant_id, org_id)
        assert found is not None
        return found

    async def blocked_domains(self, tenant_id: UUID) -> list[str]:
        return sorted(await self._orgs.blocked_domains(tenant_id))

    async def set_domain(
        self, tenant_id: UUID, domain: str, *, stop: bool, by: UUID | None
    ) -> list[str]:
        cleaned = clean_domain(domain)
        if stop:
            await self._orgs.block_domain(tenant_id, cleaned, by=by, now=self._clock())
        else:
            await self._orgs.unblock_domain(tenant_id, cleaned)
        # The domain is an organization's, not a person's; it is still left out of the
        # record, like every other detail that could point at a lead.
        await self._audit("domain.do_not_contact", by=by, tenant_id=tenant_id, stop=stop)
        return await self.blocked_domains(tenant_id)


class MailDomains:
    """Whether an address's domain accepts mail, asked at most once a day per domain."""

    def __init__(
        self,
        *,
        check: DomainCheck,
        cache: DomainCheckStore,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._check = check
        self._cache = cache
        self._clock = clock or utcnow

    async def accepts(self, tenant_id: UUID, email: str) -> bool | None:
        domain = email.rpartition("@")[2].strip().lower()
        if not domain:
            return False
        if domain in FREE_MAIL:
            return True
        day = self._clock().date()
        cached = await self._cache.get(tenant_id, domain, day)
        if cached is not None:
            return cached
        found = await asyncio.to_thread(self._check.accepts_mail, domain)
        if found is not None:
            await self._cache.save(tenant_id, domain, day, found)
        return found


def held_by_mx(email: str) -> str:
    domain = email.rpartition("@")[2].lower()
    return (
        f"The domain {domain} does not accept email (no mail server found), so Sam is "
        "holding this contact. Check the address."
    )
