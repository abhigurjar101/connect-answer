"""The referral portal's wiring: its ports to the modules around Intake.

The client's locations are `tenants`' branches (through the same `DefaultBillingBranch`
Intake uses to pick a branch); the facilities are the `directory`'s places; the
organization's name and phone are what `orders` prints on its forms; the code and the
invitation go by the platform's email sender (a referral source is not a contact, so not
through `messaging`, whose consent rules are for patients); the CAPTCHA is the patient
portal's (`hosts.portal.build_captcha`); the files are kept in Intake's file store; and on
Intake's pass the registrations go to Intake's engine (`hosts.scheduler.intake`).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.directory.wiring import directory_service
from connect.composition.messaging.email import build_email_sender
from connect.composition.orders.wiring import FormPeople
from connect.composition.portal.wiring import build_captcha
from connect.composition.tenants.branches import DefaultBillingBranch
from connect.integrations.ports import EmailSender
from connect.modules.intake.api.referral_portal_routes import ReferralRuntime
from connect.modules.intake.application.ports import Files, Outside
from connect.modules.intake.application.referral_portal import (
    CaseMarks,
    FacilityView,
    IntakeIn,
    OrganizationView,
    ReferralDesk,
    ReferralHandover,
    ReferralSignIn,
    ReferralStaff,
)
from connect.modules.intake.domain.branch_choice import BranchOffice
from connect.modules.intake.domain.referral_portal import ReferralUser
from connect.modules.intake.infrastructure.referral_portal_repository import SqlReferralStore
from connect.modules.intake.infrastructure.referral_sheet import ReferralSheetPrinter
from connect.platform.config.settings import Settings

log = structlog.get_logger(__name__)

MAX_FACILITIES = 20


class ReferralBranches:
    def __init__(self, session: AsyncSession) -> None:
        self._branches = DefaultBillingBranch(session)

    async def offices(self, tenant_id: UUID) -> list[BranchOffice]:
        return await self._branches.offices(tenant_id)


class ReferralFacilities:
    """The directory's places, as the referral portal names a referral source's facility."""

    def __init__(self, session: AsyncSession) -> None:
        self._directory = directory_service(session)

    async def facility(self, tenant_id: UUID, place_id: UUID) -> FacilityView | None:
        found = await self._directory.place(tenant_id, place_id)
        if found is None or found.tenant_id != tenant_id:
            return None
        return FacilityView(found.id, found.name, found.active, found.city, found.state)

    async def facilities(
        self, tenant_id: UUID, place_ids: Sequence[UUID]
    ) -> dict[UUID, FacilityView]:
        found: dict[UUID, FacilityView] = {}
        for place_id in place_ids:
            view = await self.facility(tenant_id, place_id)
            if view is not None:
                found[place_id] = view
        return found

    async def search(self, tenant_id: UUID, text: str, limit: int) -> list[FacilityView]:
        places, _ = await self._directory.places(
            tenant_id, query=text.strip(), limit=min(limit, MAX_FACILITIES)
        )
        return [
            FacilityView(place.id, place.name, place.active, place.city, place.state)
            for place in places
            if place.active
        ]


class ReferralOrganizations:
    def __init__(self, session: AsyncSession) -> None:
        self._people = FormPeople(session)

    async def organization(self, tenant_id: UUID) -> OrganizationView:
        found = await self._people.organization(tenant_id, None)
        return OrganizationView(name=found.name or "Your provider", phone=found.phone)


class EmailReferralMail:
    """The code and the invitation by the platform's email sender. Their words are never
    kept; a failure is logged with no address."""

    def __init__(self, sender: EmailSender) -> None:
        self._sender = sender

    async def _send(self, to: str, subject: str, body: str, event: str) -> bool:
        try:
            await asyncio.to_thread(self._sender.send, to=to, subject=subject, body=body)
        except Exception as error:
            log.info(event, error=type(error).__name__)
            return False
        return True

    async def send_code(self, tenant_id: UUID, email: str, code: str, organization: str) -> bool:
        return await self._send(
            email,
            f"{organization}: your referral portal code",
            f"{code} is your code to sign in to {organization}'s referral portal."
            " It works for 10 minutes. If you did not ask for it, you can ignore this email.",
            "referral_portal.code_not_sent",
        )

    async def send_invite(
        self, tenant_id: UUID, user: ReferralUser, organization: str, url: str
    ) -> bool:
        return await self._send(
            user.email,
            f"{organization} invites you to send referrals online",
            f"Hello {user.first_name},\n\n{organization} invites you to send patient referrals"
            f" online: register a patient, upload the order, notes and face sheet, and see"
            f" where each referral stands.\n\nOpen {url} and sign in with this email address"
            f" ({user.email}). We will email you a code each time; there is no password.\n",
            "referral_portal.invite_not_sent",
        )


class HeldReferralMail:
    """Sending is held (a developer's machine, a test environment): nothing leaves. On a
    developer's machine the page shows the code instead."""

    def __init__(self, local: bool) -> None:
        self._local = local

    async def send_code(self, tenant_id: UUID, email: str, code: str, organization: str) -> bool:
        return self._local

    async def send_invite(
        self, tenant_id: UUID, user: ReferralUser, organization: str, url: str
    ) -> bool:
        return False


def referral_handover(
    session: AsyncSession, engine: IntakeIn, cases: CaseMarks, outside: Outside
) -> ReferralHandover:
    """Intake's pass hands the registrations to this engine, on the pass's session."""
    return ReferralHandover(
        SqlReferralStore(session),
        engine,
        cases,
        outside.files,
        ReferralFacilities(session),
        ReferralBranches(session),
        ReferralOrganizations(session),
        sheets=ReferralSheetPrinter(),
        editor=outside.editor,
    )


def referral_portal_url(settings: Settings) -> Callable[[UUID], str]:
    base = settings.web_base_url.rstrip("/")
    return lambda tenant_id: f"{base}/p/referrals/{tenant_id}"


def build_referral_runtime(settings: Settings, files: Files) -> ReferralRuntime:
    local = settings.env == "local"
    mail = (
        HeldReferralMail(local)
        if settings.sends_held
        else EmailReferralMail(build_email_sender(settings))
    )
    captcha = build_captcha(settings)
    show_codes = local and settings.sends_held
    url = referral_portal_url(settings)

    def sign_in(session: AsyncSession) -> ReferralSignIn:
        return ReferralSignIn(
            SqlReferralStore(session),
            mail,
            ReferralOrganizations(session),
            captcha=captcha,
            show_codes=show_codes,
        )

    def desk(session: AsyncSession) -> ReferralDesk:
        return ReferralDesk(
            SqlReferralStore(session),
            files,
            ReferralBranches(session),
            ReferralFacilities(session),
            ReferralOrganizations(session),
        )

    def staff(session: AsyncSession) -> ReferralStaff:
        return ReferralStaff(
            SqlReferralStore(session),
            files,
            ReferralBranches(session),
            ReferralFacilities(session),
            ReferralOrganizations(session),
            mail,
            portal_url=url,
        )

    return ReferralRuntime(sign_in=sign_in, desk=desk, staff=staff)
