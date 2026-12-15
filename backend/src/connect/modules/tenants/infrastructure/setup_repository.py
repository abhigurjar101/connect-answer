"""SQL storage for onboarding: profile, branches, skipped sections, members, invitations.

Every query names the tenant. Row-level security checks it again.
"""

from dataclasses import replace
from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.tenants.domain.branch_details import (
    branch_details_of,
    stored_branch_details,
)
from connect.modules.tenants.domain.branch_tree import BranchLink
from connect.modules.tenants.domain.invitation import InvitableRole, Invitation
from connect.modules.tenants.domain.membership import Membership
from connect.modules.tenants.domain.organization import Address, Branch, TenantProfile
from connect.modules.tenants.domain.tenant import Tenant
from connect.modules.tenants.infrastructure.models import (
    BranchRow,
    InvitationRow,
    MembershipRow,
    OnboardingSkipRow,
    ProfileRow,
    TenantRow,
)
from connect.modules.tenants.infrastructure.repository import to_membership, to_tenant
from connect.platform.cache import SESSION, note_change
from connect.platform.common.errors import ConflictError
from connect.platform.common.time import utcnow
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place


def _rowcount(result: object) -> int:
    count = getattr(result, "rowcount", 0)
    return count if isinstance(count, int) else 0


def _address(row: ProfileRow | BranchRow) -> Address:
    return Address(
        line1=row.address_line1,
        line2=row.address_line2,
        city=row.city,
        state=row.state,
        postal_code=row.postal_code,
    )


def _tax_id_place(tenant_id: UUID) -> bytes:
    return place("tenant_profiles", "tax_id", tenant_id)


def to_profile(row: ProfileRow, *, tax_id: str) -> TenantProfile:
    return TenantProfile(
        tenant_id=row.tenant_id,
        legal_name=row.legal_name,
        tax_id=tax_id,
        npi=row.npi,
        address=_address(row),
        go_live_date=row.go_live_date,
        updated_at=row.updated_at,
        phone=row.phone,
        fax=row.fax,
        email=row.email,
    )


def _branch_tax_id_place(branch_id: UUID) -> bytes:
    return place("tenant_branches", "tax_id", branch_id)


def _bank_account_place(branch_id: UUID) -> bytes:
    return place("tenant_branches", "bank_account", branch_id)


def to_branch(row: BranchRow, *, tax_id: str = "") -> Branch:
    return Branch(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        address=_address(row),
        phone=row.phone,
        npi=row.npi,
        created_at=row.created_at,
        updated_at=row.updated_at,
        tax_id=tax_id,
        ptan=row.ptan,
        taxonomy_code=row.taxonomy_code,
        time_zone=row.time_zone,
        default_billing=row.default_billing,
        active=row.active,
        legacy_id=row.legacy_id,
        source=row.source,
        parent_branch_id=row.parent_branch_id,
        parent_from=row.parent_from,
        parent_until=row.parent_until,
    )


def to_invitation(row: InvitationRow) -> Invitation:
    role: InvitableRole = row.role
    return Invitation(
        id=row.id,
        tenant_id=row.tenant_id,
        email=row.email,
        role=role,
        invited_by=row.invited_by,
        created_at=row.created_at,
        expires_at=row.expires_at,
        accepted_at=row.accepted_at,
        revoked_at=row.revoked_at,
    )


class SqlTenantLifecycle:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: UUID) -> Tenant | None:
        row = await self._session.get(TenantRow, tenant_id)
        return None if row is None else to_tenant(row)

    async def request_go_live(self, tenant_id: UUID) -> bool:
        moved = _rowcount(
            await self._session.execute(
                update(TenantRow)
                .where(TenantRow.id == tenant_id, TenantRow.lifecycle_status == "onboarding")
                .values(lifecycle_status="pending_approval", go_live_requested_at=utcnow())
            )
        )
        self._session.expire_all()
        return moved == 1


class SqlProfileStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: UUID) -> TenantProfile | None:
        row = await self._session.get(ProfileRow, tenant_id)
        if row is None:
            return None
        # Sealed when saved since D38; older rows still hold the plaintext until sealed.
        tax_id = row.tax_id
        if row.tax_id_sealed is not None:
            cipher = await field_cipher(self._session)
            tax_id = cipher.open(row.tax_id_sealed, _tax_id_place(tenant_id))
        return to_profile(row, tax_id=tax_id)

    async def save(self, profile: TenantProfile, *, updated_by: UUID, now: datetime) -> None:
        row = await self._session.get(ProfileRow, profile.tenant_id)
        if row is None:
            row = ProfileRow(tenant_id=profile.tenant_id, updated_at=now)
            self._session.add(row)
        row.legal_name = profile.legal_name
        await self.seal_tax_id(row, profile.tax_id)
        row.npi = profile.npi
        row.address_line1 = profile.address.line1
        row.address_line2 = profile.address.line2
        row.city = profile.address.city
        row.state = profile.address.state
        row.postal_code = profile.address.postal_code
        row.go_live_date = profile.go_live_date
        row.phone = profile.phone
        row.fax = profile.fax
        row.email = profile.email
        row.updated_at = now
        row.updated_by = updated_by
        await self._session.flush()

    async def seal_tax_id(self, row: ProfileRow, tax_id: str) -> None:
        """Store the tax id sealed and empty the plaintext column. An empty tax id stores
        nothing."""
        row.tax_id = ""
        if not tax_id:
            row.tax_id_sealed = None
            return
        cipher = await field_cipher(self._session)
        row.tax_id_sealed = cipher.seal(tax_id, _tax_id_place(row.tenant_id))


class SqlBranchStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list(self, tenant_id: UUID) -> list[Branch]:
        rows = await self._session.scalars(
            select(BranchRow)
            .where(BranchRow.tenant_id == tenant_id)
            .order_by(BranchRow.name, BranchRow.id)
        )
        return [await self._branch(row) for row in rows]

    async def get(self, tenant_id: UUID, branch_id: UUID) -> Branch | None:
        row = await self._row(tenant_id, branch_id)
        return None if row is None else await self._branch(row)

    async def default_billing(self, tenant_id: UUID) -> Branch | None:
        row = await self._session.scalar(
            select(BranchRow).where(
                BranchRow.tenant_id == tenant_id,
                BranchRow.default_billing.is_(True),
                BranchRow.active.is_(True),
            )
        )
        return None if row is None else await self._branch(row)

    async def clear_default_billing(self, tenant_id: UUID, *, keep: UUID) -> None:
        await self._session.execute(
            update(BranchRow)
            .where(
                BranchRow.tenant_id == tenant_id,
                BranchRow.id != keep,
                BranchRow.default_billing.is_(True),
            )
            .values(default_billing=False)
            .execution_options(synchronize_session="fetch")
        )
        await self._session.flush()

    async def add(self, branch: Branch) -> None:
        row = BranchRow(id=branch.id, tenant_id=branch.tenant_id, created_at=branch.created_at)
        await self._copy(branch, row)
        self._session.add(row)
        await self._session.flush()

    async def update(self, branch: Branch) -> None:
        row = await self._row(branch.tenant_id, branch.id)
        if row is not None:
            await self._copy(branch, row)
            await self._session.flush()

    async def delete(self, tenant_id: UUID, branch_id: UUID) -> bool:
        return (
            _rowcount(
                await self._session.execute(
                    delete(BranchRow).where(
                        BranchRow.tenant_id == tenant_id, BranchRow.id == branch_id
                    )
                )
            )
            == 1
        )

    async def links(self, tenant_id: UUID) -> list[BranchLink]:
        """Every branch's parent link (a branch with none has `parent_id` None)."""
        rows = await self._session.execute(
            select(
                BranchRow.id,
                BranchRow.parent_branch_id,
                BranchRow.parent_from,
                BranchRow.parent_until,
            ).where(BranchRow.tenant_id == tenant_id)
        )
        return [BranchLink(id_, parent, start, end) for id_, parent, start, end in rows]

    async def set_link(self, tenant_id: UUID, link: BranchLink, *, now: datetime) -> bool:
        """Only the parent columns change; the rest of the branch is left as it is."""
        moved = _rowcount(
            await self._session.execute(
                update(BranchRow)
                .where(BranchRow.tenant_id == tenant_id, BranchRow.id == link.branch_id)
                .values(
                    parent_branch_id=link.parent_id,
                    parent_from=link.starts_on if link.parent_id else None,
                    parent_until=link.ends_on if link.parent_id else None,
                    updated_at=now,
                )
                .execution_options(synchronize_session="fetch")
            )
        )
        await self._session.flush()
        return moved == 1

    async def _row(self, tenant_id: UUID, branch_id: UUID) -> BranchRow | None:
        return await self._session.scalar(
            select(BranchRow).where(BranchRow.tenant_id == tenant_id, BranchRow.id == branch_id)
        )

    async def _branch(self, row: BranchRow) -> Branch:
        tax_id = ""
        if row.tax_id_sealed is not None:
            cipher = await field_cipher(self._session)
            tax_id = cipher.open(row.tax_id_sealed, _branch_tax_id_place(row.id))
        bank_account = ""
        if row.bank_account_sealed is not None:
            cipher = await field_cipher(self._session)
            bank_account = cipher.open(row.bank_account_sealed, _bank_account_place(row.id))
        return replace(
            to_branch(row, tax_id=tax_id),
            bank_account=bank_account,
            details=branch_details_of(row.details),
        )

    async def _copy(self, branch: Branch, row: BranchRow) -> None:
        row.name = branch.name
        row.address_line1 = branch.address.line1
        row.address_line2 = branch.address.line2
        row.city = branch.address.city
        row.state = branch.address.state
        row.postal_code = branch.address.postal_code
        row.phone = branch.phone
        row.npi = branch.npi
        row.updated_at = branch.updated_at
        # Sealed with the organization's data key, bound to this branch's row; an empty
        # tax id stores nothing.
        if branch.tax_id:
            cipher = await field_cipher(self._session)
            row.tax_id_sealed = cipher.seal(branch.tax_id, _branch_tax_id_place(branch.id))
        else:
            row.tax_id_sealed = None
        row.ptan = branch.ptan
        row.taxonomy_code = branch.taxonomy_code
        row.time_zone = branch.time_zone
        row.default_billing = branch.default_billing
        row.active = branch.active
        row.legacy_id = branch.legacy_id
        row.source = branch.source
        if branch.details is not None:
            row.details = stored_branch_details(branch.details)
        if branch.bank_account:
            cipher = await field_cipher(self._session)
            row.bank_account_sealed = cipher.seal(
                branch.bank_account, _bank_account_place(branch.id)
            )
        else:
            row.bank_account_sealed = None


class SqlSkipStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list(self, tenant_id: UUID) -> frozenset[str]:
        return frozenset(
            await self._session.scalars(
                select(OnboardingSkipRow.section).where(OnboardingSkipRow.tenant_id == tenant_id)
            )
        )

    async def add(self, tenant_id: UUID, section: str, *, now: datetime) -> None:
        if await self._session.get(OnboardingSkipRow, (tenant_id, section)) is None:
            self._session.add(
                OnboardingSkipRow(tenant_id=tenant_id, section=section, skipped_at=now)
            )
            await self._session.flush()

    async def remove(self, tenant_id: UUID, section: str) -> None:
        await self._session.execute(
            delete(OnboardingSkipRow).where(
                OnboardingSkipRow.tenant_id == tenant_id, OnboardingSkipRow.section == section
            )
        )


class SqlMemberStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list(self, tenant_id: UUID) -> list[Membership]:
        rows = await self._session.scalars(
            select(MembershipRow)
            .where(MembershipRow.tenant_id == tenant_id)
            .order_by(MembershipRow.created_at, MembershipRow.id)
        )
        return [to_membership(row) for row in rows]

    async def get(self, tenant_id: UUID, user_id: UUID) -> Membership | None:
        row = await self._session.scalar(
            select(MembershipRow).where(
                MembershipRow.tenant_id == tenant_id, MembershipRow.user_id == user_id
            )
        )
        return None if row is None else to_membership(row)

    async def set_role(self, tenant_id: UUID, user_id: UUID, role: InvitableRole) -> None:
        await self._session.execute(
            update(MembershipRow)
            .where(MembershipRow.tenant_id == tenant_id, MembershipRow.user_id == user_id)
            .values(role=role)
        )
        note_change(self._session, SESSION, str(user_id))

    async def remove(self, tenant_id: UUID, user_id: UUID) -> None:
        await self._session.execute(
            delete(MembershipRow).where(
                MembershipRow.tenant_id == tenant_id, MembershipRow.user_id == user_id
            )
        )
        note_change(self._session, SESSION, str(user_id))


class SqlInvitationStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list(self, tenant_id: UUID) -> list[Invitation]:
        rows = await self._session.scalars(
            select(InvitationRow)
            .where(InvitationRow.tenant_id == tenant_id)
            .order_by(InvitationRow.created_at.desc(), InvitationRow.id)
        )
        return [to_invitation(row) for row in rows]

    async def get(self, tenant_id: UUID, invitation_id: UUID) -> Invitation | None:
        row = await self._session.scalar(
            select(InvitationRow).where(
                InvitationRow.tenant_id == tenant_id, InvitationRow.id == invitation_id
            )
        )
        return None if row is None else to_invitation(row)

    async def add(self, invitation: Invitation) -> None:
        self._session.add(
            InvitationRow(
                id=invitation.id,
                tenant_id=invitation.tenant_id,
                email=invitation.email,
                role=invitation.role,
                token_hash=None,
                invited_by=invitation.invited_by,
                created_at=invitation.created_at,
                expires_at=invitation.expires_at,
                accepted_at=None,
                revoked_at=None,
            )
        )
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise ConflictError("an invitation is already open for this address") from exc

    async def revoke(self, invitation_id: UUID, *, now: datetime) -> None:
        await self._session.execute(
            update(InvitationRow)
            .where(InvitationRow.id == invitation_id, InvitationRow.revoked_at.is_(None))
            .values(revoked_at=now)
        )
