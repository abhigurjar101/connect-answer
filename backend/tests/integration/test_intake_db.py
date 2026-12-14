# pyright: reportPrivateUsage=false
"""Intake against PostgreSQL: a whole order through the real queries, patient details
sealed in the database, a patient found again by fingerprint, and nothing of one
organization in another's database."""

import json
from dataclasses import asdict, replace
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.billing.wiring import build_payment_provider, payment_services
from connect.composition.contacts.wiring import contact_service, profile_service
from connect.composition.coverage.wiring import authorization_service, payer_service, policy_service
from connect.composition.directory.wiring import directory_service
from connect.composition.intake.wiring import intake_lists, intake_payments, intake_store
from connect.composition.messaging.wiring import messaging_service
from connect.composition.rules.wiring import rule_service
from connect.integrations.documents.pages import DocumentPages
from connect.modules.intake.application.board import OrderBoard
from connect.modules.intake.application.communications import MessageDesk
from connect.modules.intake.application.compliance import ComplianceDesk
from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.engine import Engine as IntakeEngine
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.application.patient import PatientDesk
from connect.modules.intake.application.qualification_rules import QualificationRules
from connect.modules.intake.application.queues import QueueDesk
from connect.modules.intake.domain.authorization import CallRecord
from connect.modules.intake.domain.board import clean_filter
from connect.modules.intake.domain.case import Case, Resolution, overall
from connect.modules.intake.domain.directory import Facility
from connect.modules.intake.domain.lcd import Lcd
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.domain.order_checks import ManualSameSimilar, manual_result
from connect.modules.intake.domain.rules import Group, Requirement, RuleSet
from connect.modules.intake.domain.setup import Payment
from connect.modules.intake.tests import fakes
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, USER, World
from connect.modules.intake.tests.test_page_tools import NO_NAME, PdfWords, pdf_of
from connect.platform.common.errors import ConflictError
from connect.platform.config.settings import Settings
from connect.platform.persistence.audit_log import SqlAuditLog
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

LOCAL = Settings(env="local", auth_dev_bypass=False)


async def _hire(session: AsyncSession, world: World, tenant_id: UUID) -> IntakeEngine:
    """The sample employee, rules, fee schedule and payers, saved through the real store."""
    store = intake_store(session)
    sample = world.store.agents[fakes.TENANT]
    await store.save_agent(replace(sample, tenant_id=tenant_id))
    await payer_service(session).replace_all(tenant_id, world.payer_list)
    await store.replace_fee_lines(tenant_id, world.store.fees)
    for rule_set in world.store.rules.values():
        await store.save_rule_set(tenant_id, rule_set, by=fakes.USER)
    return IntakeEngine(
        store,
        world.outside,
        lists=intake_lists(session),
        directory=directory_service(session),
        payers=payer_service(session),
        contacts=contact_service(session),
        profiles=profile_service(session),
        policies=policy_service(session),
        authorizations=authorization_service(session),
        messaging=messaging_service(session, (world.outbox, world.outbox), now=lambda: world.clock),
        now=lambda: world.clock,
    )


async def _fax(engine: IntakeEngine, tenant_id: UUID, body: str = CPAP_FAX) -> Case:
    fax = await engine.receive(
        tenant_id, data=body.encode(), content_type="text/plain", source="upload", sender="t"
    )
    cases = await engine.sort(tenant_id, fax.id)
    assert len(cases) == 1
    return await engine.advance(tenant_id, cases[0].id)


async def test_a_clean_order_runs_from_fax_to_hand_over_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        case = await _fax(engine, TENANT)
        assert (case.stage, case.state, case.waiting_for) == (
            "authorization",
            "waiting",
            "authorization",
        )
        await session.commit()

        world.later(hours=25)
        assert await engine.run_due(TENANT) == 1
        case = await store.get_case(TENANT, case.id)
        assert case is not None and case.reason == "patient_not_responding"
        assert case.patient_id is not None and case.order_id is not None
        await engine.patients.save_consent(
            TENANT, case.patient_id, Consent(text=True, phone="5550100142")
        )
        assert (await engine.patients.consent(TENANT, case.patient_id)).channels() == ("text",)

        item = (await store.items(TENANT, case_id=case.id))[0]
        case = await engine.resolve(TENANT, item.id, Resolution("retry"), by=USER)
        assert case.waiting_for == "patient"
        case = await engine.event(TENANT, case.id, "registered")
        case = await engine.event(TENANT, case.id, "setup_done")
        assert (case.stage, case.state) == ("done", "done")
        order = await store.get_order(TENANT, case.order_id)  # pyright: ignore[reportArgumentType]
        assert order is not None and order.state == "done" and order.external_id in world.dme.orders
        assert order.number == "ORD-000001" and case.number == "IN-000001"
        # What the hand-over did is kept with the order's sealed details and reads back.
        done = order.extras.handover
        assert done is not None and (done.external_id, done.matched) == (order.external_id, True)
        assert done.documents_attached is None  # The simulator does not say what it did.

        # The faxes of given orders, and the faxes since a time (the board and work list).
        assert [f.id for f in await store.get_faxes(TENANT, [case.fax_id, uuid4()])] == [
            case.fax_id
        ]
        assert [f.id for f in await store.list_faxes(TENANT, limit=5, since=NOW)] == [case.fax_id]
        assert await store.list_faxes(TENANT, limit=5, since=world.clock) == []

        desk = IntakeDesk(store, engine, now=lambda: world.clock)
        live = await desk.live(TENANT)
        assert live.no_touch_percent == 0 and live.needs_you == 0
        assert live.activity[0].text == "Order ORD-000001 entered and read back."
        view = await desk.case(TENANT, case.id)
        assert view.patient is not None and view.patient.details.last_name == "Sampleton"
        assert all(step.state == "done" for step in view.path)
        # Confidence is kept with the case: each value's level and each step's.
        assert {value.confidence for value in view.case.values} == {"high"}
        assert [step.stage for step in view.case.steps][:3] == ["sort", "read", "patient"]
        assert overall(view.case).level == "high"
        assert all(s.confidence is not None for s in view.path if s.stage != "documents")
        numbers = await desk.numbers(TENANT)
        assert (numbers.faxes, numbers.cases, numbers.new_patients, numbers.finished) == (
            1,
            1,
            1,
            1,
        )
        assert len(await desk.rule_sets(TENANT)) == 2
        saved = await desk.save_rule_set(
            TENANT,
            Actor(USER, administrator=True),
            hcpcs="e0601",
            payer_id="",
            name="CPAP",
            requirements=(await desk.rule_sets(TENANT))[0].requirements,
        )
        assert saved.version == 2
        await session.commit()


async def test_patient_details_are_sealed_and_a_patient_is_found_again_by_fingerprint(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        first = await _fax(engine, TENANT)
        other_product = CPAP_FAX.split("\f")[0].replace("E0601, E0562", "E0570")
        second = await _fax(engine, TENANT, other_product)
        assert second.patient_id == first.patient_id
        assert "patient:existing" in second.marks
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        stored = (
            await session.execute(
                text(
                    "SELECT coalesce(string_agg(encode(details_sealed, 'escape'), ''), '')"
                    " || (SELECT string_agg(encode(values_sealed, 'escape'), '') FROM intake_cases)"
                    " || (SELECT string_agg(text, ' ') FROM intake_activity)"
                    " || (SELECT string_agg(detail, ' ') FROM intake_cases)"
                    " || (SELECT coalesce(string_agg(encode(details_sealed, 'escape'), ''), '')"
                    "     FROM contacts_patient_profiles)"
                    " FROM contacts_people"
                )
            )
        ).scalar_one()
        for secret in ("Sampleton", "sampleton", "1957", "ZZT0001234", "Example Street"):
            assert secret not in stored
        assert (
            await session.execute(text("SELECT count(*) FROM contacts_people"))
        ).scalar_one() == 1


async def test_checks_ahead_attempts_and_the_payers_answer_are_kept_sealed(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    world.store.fees = [replace(world.store.fees[0], price_type="RENT"), *world.store.fees[1:]]
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        case = await _fax(engine, TENANT, CPAP_FAX.split("\f")[0])
        assert (case.stage, case.waiting_for) == ("documents", "doctor")
        await session.commit()

        saved = await store.get_case(TENANT, case.id)
        assert saved is not None and saved.coverage is not None
        assert saved.coverage.raw and "SIM-EB-" in saved.coverage.raw
        assert [check.stage for check in saved.ahead] == [
            "eligibility",
            "same_similar",
            "authorization",
        ]
        assert [attempt.result for attempt in saved.eligibility_tries] == ["active"]
        order = await store.get_order(TENANT, case.order_id)  # pyright: ignore[reportArgumentType]
        assert order is not None and order.new_setup and order.extras.type_by == "intake"
        assert order.items[0].price_type == "RENT"
        assert (await store.fee_lines(TENANT))[0].price_type == "RENT"
        agent = await store.agent(TENANT)
        assert agent is not None and agent.settings.eligibility_attempts == 3

    async with tenant_dbs.session(TENANT, admin=True) as session:
        plain = (
            await session.execute(
                # The plain column holds nothing now: the coverage is in the sealed values.
                text("SELECT count(*) FROM intake_cases WHERE jsonb_typeof(coverage) = 'object'")
            )
        ).scalar_one()
        assert plain == 0
        sealed = (
            await session.execute(
                text("SELECT string_agg(encode(values_sealed, 'escape'), '') FROM intake_cases")
            )
        ).scalar_one()
        assert "SIM-EB-" not in sealed and "Simulated plan" not in sealed


async def test_marks_pages_classified_and_the_work_list_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    world.set_settings(sla_hours=24)
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        case = await _fax(engine, TENANT, CPAP_FAX.split("\f")[0])
        assert case.stage == "documents"
        case = await engine.mark_requirement(
            TENANT, case.id, "document:study", True, "Fixture reason seen by phone", by=USER
        )
        case = await engine.reclassify(TENANT, case.id, 1, "prescription", by=USER)
        await session.commit()

        saved = await store.get_case(TENANT, case.id)
        assert saved is not None
        assert {check.id: check.passed for check in saved.checks}["document:study"] is False
        assert [(m.requirement, m.passed, m.note, m.by) for m in saved.rule_marks] == [
            ("document:study", True, "Fixture reason seen by phone", USER)
        ]
        assert [(p.page, p.kind, p.by) for p in saved.classified] == [(1, "prescription", USER)]
        assert saved.missing == ("AHI",)
        agent = await store.agent(TENANT)
        assert agent is not None and agent.settings.sla_hours == 24

        desk = IntakeDesk(store, engine, files=world.files, now=lambda: world.clock)
        work = await desk.work(TENANT)
        assert [(row.case.id, row.status.key, row.over) for row in work.rows] == [
            (case.id, "docs_missing", False)
        ]
        assert work.sla_hours == 24

    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = (
            await session.execute(
                text("SELECT string_agg(encode(values_sealed, 'escape'), '') FROM intake_cases")
            )
        ).scalar_one()
        assert "Fixture reason" not in sealed


async def test_the_form_reference_messages_and_wording_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        messages = MessageDesk(store, engine, now=lambda: world.clock)
        admin = Actor(USER, administrator=True)
        await messages.save_template(
            TENANT, admin, "follow_up", "text", "Hi {first_name}: {link} Reply STOP to stop."
        )
        await messages.save_template(TENANT, admin, "follow_up", "text", "")
        saved = await store.template(TENANT, "follow_up", "text")
        assert saved is not None and (saved.version, saved.body) == (2, "")

        case = await _fax(engine, TENANT, CPAP_FAX.split("\f")[0])
        assert case.stage == "documents" and case.form_reference.startswith("OS-")
        found = await store.case_by_reference(TENANT, case.form_reference)
        assert found is not None and found.id == case.id
        assert await store.case_by_reference(TENANT, "OS-0000-0000") is None
        timeline = await store.messages(TENANT, case.id)
        assert {(m.kind, m.status) for m in timeline} == {
            ("order_received", "no_consent"),
            ("doctor_request", "sent"),
            ("waiting_on_doctor", "no_consent"),
        }
        request = next(m for m in timeline if m.kind == "doctor_request")
        assert request.provider_id and request.audience == "doctor"
        by_provider = await store.message_by_provider(TENANT, request.provider_id)
        assert by_provider is not None and by_provider.id == request.id

        assert case.patient_id is not None
        await engine.patients.save_consent(
            TENANT, case.patient_id, Consent(text=True, phone="5550100142")
        )
        when = world.clock + timedelta(hours=2)
        await messages.send(TENANT, admin, case.id, kind="follow_up", channel="text", when=when)
        scheduled = next(m for m in await store.messages(TENANT, case.id) if m.kind == "follow_up")
        assert (scheduled.status, scheduled.send_at, scheduled.scheduled_by) == (
            "scheduled",
            when,
            USER,
        )
        assert await store.due_messages(TENANT, world.clock) == []
        assert [m.id for m in await store.due_messages(TENANT, when)] == [scheduled.id]
        await messages.cancel(TENANT, admin, case.id, scheduled.id)
        cancelled = await store.get_message(TENANT, scheduled.id)
        assert cancelled is not None and cancelled.status == "cancelled"
        assert await store.due_messages(TENANT, when) == []

        # The office's reply comes back with the form on top and is filed by its reference.
        reply = (
            f"ORDER STATUS\nReference {case.form_reference}\nPatient: T.S.\n"
            "\fSLEEP STUDY\nAHI: 22 events per hour\n"
        )
        filed = await _fax(engine, TENANT, reply)
        assert filed.filed_on == case.order_id
        resumed = await store.get_case(TENANT, case.id)
        assert resumed is not None and resumed.missing == () and resumed.stage == "authorization"
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        columns = (
            (
                await session.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_name = 'messaging_messages'"
                    )
                )
            )
            .scalars()
            .all()
        )
        # Intake keeps no words with a message; messaging keeps them only when asked, sealed.
        assert "body" not in columns and "template_key" in columns


async def test_the_patient_steps_and_the_compliance_monitor_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    dob = "03/04/1957"
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session, payments=intake_payments(LOCAL))
        world.set_settings(compliance_soon_days=(40, 30, 30, 30), patient_steps_off=frozenset())
        await store.save_agent(replace(world.store.agents[fakes.TENANT], tenant_id=TENANT))
        agent = await store.agent(TENANT)
        assert agent is not None and agent.settings.compliance_soon_days == (40, 30, 30, 30)
        assert agent.settings.setup_days == (0, 1, 2, 3, 4)

        case = await _fax(engine, TENANT)
        world.later(hours=25)
        await engine.run_due(TENANT)
        case = await store.get_case(TENANT, case.id)
        assert case is not None and case.patient_id is not None
        await engine.patients.save_consent(
            TENANT, case.patient_id, Consent(text=True, phone="5550100142")
        )
        item = (await store.items(TENANT, case_id=case.id))[0]
        await engine.resolve(TENANT, item.id, Resolution("retry"), by=USER)
        case = await engine.event(TENANT, case.id, "registered")
        assert (case.stage, case.waiting_for) == ("schedule", "setup")

        patients = PatientDesk(store, engine, now=lambda: world.clock, outside=world.outside)
        _page, journey = await patients.verify(TENANT, case.id, "schedule", birth_date=dob)
        paper = journey.papers[0]
        await patients.sign(
            TENANT,
            case.id,
            "schedule",
            birth_date=dob,
            document=paper.kind,
            name="Testa Sampleton",
            drawing=b"",
            version=paper.version,
            ip="203.0.113.9",
            user_agent="Synthetic",
        )
        with pytest.raises(ConflictError):
            await patients.sign(
                TENANT,
                case.id,
                "schedule",
                birth_date=dob,
                document=paper.kind,
                name="Testa Sampleton",
                drawing=b"",
                version=paper.version,
                ip="",
                user_agent="",
            )
        signed = await store.signatures(TENANT, case.id)
        assert [(s.name, s.ip, s.version_hash) for s in signed] == [
            ("Testa Sampleton", "203.0.113.9", paper.version)
        ]
        slot = journey.slots[0]
        await patients.setup(
            TENANT,
            case.id,
            "schedule",
            birth_date=dob,
            kind="home",
            starts_at=slot.starts_at,
            address="12 Example Street",
            reminder=True,
        )
        assert await store.taken_slots(
            TENANT, slot.starts_at, slot.starts_at + timedelta(minutes=1)
        ) == [slot.starts_at]
        item = next(i for i in await store.items(TENANT, case_id=case.id) if i.state == "open")
        assert item.reason == "confirm_setup_time"
        await engine.resolve(TENANT, item.id, Resolution("confirm_time"), by=USER)
        booked = await store.appointments(TENANT, case.id)
        assert [(a.status, a.address, a.decided_by) for a in booked] == [
            ("confirmed", "12 Example Street", USER)
        ]

        # The link is kept by billing, which records a payment only from the provider's
        # own answer: the local fake provider made the session and says it is paid.
        provider = build_payment_provider(LOCAL)
        assert provider is not None
        made = provider.create_session(
            amount_cents=24000, description="x", return_url="", idempotency_key=str(case.id)
        )
        payment = Payment(
            id=uuid4(),
            tenant_id=TENANT,
            case_id=case.id,
            amount_cents=24000,
            status="pending",
            created_at=world.clock,
            updated_at=world.clock,
            session_id=made.id,
            url=made.url,
            contact_id=case.patient_id,
        )
        await store.save_payment(payment)
        await store.save_payment(replace(payment, status="paid"))
        kept = await store.payment(TENANT, case.id)
        assert kept is not None and kept.status == "paid" and kept.amount_cents == 24000
        paid, _total = await payment_services(LOCAL)(session).payments(
            TENANT, contact_id=case.patient_id
        )
        assert [p.amount_cents for p in paid] == [24000]

        case = await engine.event(TENANT, case.id, "setup_done")
        assert case.state == "done" and case.order_id is not None
        order = await store.get_order(TENANT, case.order_id)
        assert order is not None
        await store.save_order(replace(order, authorization_expires="2026-12-20"))
        # Batch 5: the approved authorization's own end date is the one the monitor reads.
        for auth in await authorization_service(session).for_case(TENANT, case.id):
            if auth.status == "approved":
                await authorization_service(session).save(replace(auth, ends="2026-12-20"))
        assert [o.id for o in await store.active_orders(TENANT)] == [order.id]
        compliance = ComplianceDesk(store, engine, world.outside, now=lambda: world.clock)
        monitor = await compliance.monitor(TENANT)
        row = monitor.lists["authorization"][0]
        assert (row.patient, row.days_left) == ("T.S.", 26)
        result = await compliance.ask(TENANT, Actor(USER, administrator=False), [row.key])
        assert result.sent == 1
        asked = await store.compliance_messages(TENANT)
        assert len(asked) == 1 and asked[0].key.endswith(row.key)
        monitor = await compliance.monitor(TENANT)
        assert monitor.lists["authorization"][0].last_sent == world.clock
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = (
            await session.execute(text("SELECT record_sealed FROM intake_signatures"))
        ).scalar_one()
        assert b"Sampleton" not in bytes(sealed) and b"203.0.113.9" not in bytes(sealed)
        address = (
            await session.execute(text("SELECT address_sealed FROM scheduling_appointments"))
        ).scalar_one()
        assert b"Example Street" not in bytes(address)
        with pytest.raises(DBAPIError, match="cannot be changed"):
            await session.execute(text("UPDATE intake_signatures SET version_hash = 'x'"))
        await session.rollback()
        with pytest.raises(DBAPIError, match="cannot be changed"):
            await session.execute(text("DELETE FROM intake_signatures"))
        await session.rollback()


async def test_authorizations_their_log_and_an_older_order_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        world.set_settings(auth_check_hours=6, auth_check_limit=3, self_pay_allowed=True)
        world.payer_list = [
            replace(p, auth_fax="5550100300", appeal_days=45) if p.payer_id == "SHP01" else p
            for p in world.payer_list
        ]
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        agent = await store.agent(TENANT)
        assert agent is not None
        assert (
            agent.settings.auth_check_hours,
            agent.settings.auth_check_limit,
            agent.settings.self_pay_allowed,
        ) == (6, 3, True)
        payer = next(p for p in await payer_service(session).all(TENANT) if p.payer_id == "SHP01")
        assert (payer.auth_fax, payer.appeal_days) == ("5550100300", 45)

        # A denial: the payer's reason is sealed, the deadline uses the payer's days.
        case = await _fax(engine, TENANT, CPAP_FAX.replace("ZZT0001234", "DENY000123"))
        world.later(hours=7)
        await engine.run_due(TENANT)
        case = await store.get_case(TENANT, case.id)
        assert case is not None and case.reason == "denial"
        [denied] = await authorization_service(session).for_case(TENANT, case.id)
        assert (denied.status, denied.denial_reason) == ("denied", "Not medically necessary.")
        assert denied.appeal_by == (world.clock.date() + timedelta(days=45)).isoformat()
        item = (await store.items(TENANT, case_id=case.id))[0]
        assert [c.key for c in item.choices] == ["resubmit", "appeal", "self_pay", "close"]
        case = await engine.resolve(TENANT, item.id, Resolution("resubmit"), by=USER)
        first, again = await authorization_service(session).for_case(TENANT, case.id)
        assert (again.kind, again.linked_to, again.status) == ("resubmission", first.id, "pending")

        # A call with the payer: the contact is plain, the note sealed.
        case = await engine.record_call(
            TENANT,
            case.id,
            CallRecord(
                world.clock,
                "Rep Example",
                "CALL-1",
                "approved",
                note="Overturned on review.",
                number="A-900",
                ends="2027-06-30",
                units=1,
            ),
            by=USER,
        )
        assert case.stage == "registration"
        log = await authorization_service(session).log_for_case(TENANT, case.id)
        call = next(line for line in log if line.action == "call")
        assert (call.contact, call.note, call.by) == (
            "Rep Example",
            "Overturned on review.",
            USER,
        )
        assert {line.action for line in log} == {"submitted", "checked", "call"}
        order = await store.get_order(TENANT, case.order_id)  # pyright: ignore[reportArgumentType]
        assert order is not None
        assert (order.authorization_number, order.authorization_expires) == ("A-900", "2027-06-30")
        approved = await authorization_service(session).approved(TENANT)
        assert [(a.number, a.ends) for a in approved] == [("A-900", "2027-06-30")]

        # An older order: no authorization rows, only the single end date on the order.
        older = await _fax(engine, TENANT, CPAP_FAX.replace("E0601, E0562", "E0570"))
        assert older.order_id is not None
        await store.save_case(replace(older, state="done", stage="done"))
        old_order = await store.get_order(TENANT, older.order_id)
        assert old_order is not None
        await store.save_order(
            replace(old_order, authorization_number="OLD-1", authorization_expires="2026-12-10")
        )
        assert await authorization_service(session).for_case(TENANT, older.id) == []
        monitor = await ComplianceDesk(
            store, engine, world.outside, now=lambda: world.clock
        ).monitor(TENANT)
        assert [(row.order_number, row.reference) for row in monitor.lists["authorization"]] == [
            (old_order.number, "OLD-1")
        ]
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        words = (
            await session.execute(
                text("SELECT words_sealed FROM coverage_authorizations WHERE status = 'denied'")
            )
        ).scalar_one()
        assert b"medically" not in bytes(words)
        note = (
            await session.execute(
                text("SELECT note_sealed FROM coverage_authorization_log WHERE action = 'call'")
            )
        ).scalar_one()
        assert b"Overturned" not in bytes(note)
        contact = (
            await session.execute(
                text("SELECT contact FROM coverage_authorization_log WHERE action = 'call'")
            )
        ).scalar_one()
        assert contact == "Rep Example"
        with pytest.raises(DBAPIError, match="coverage_authorizations_status"):
            await session.execute(text("UPDATE coverage_authorizations SET status = 'lost'"))
        await session.rollback()


async def test_page_edits_keep_every_version_and_the_links_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    pages = DocumentPages()
    world.outside = replace(
        world.outside, words=PdfWords(), pages=pages, editor=pages, second_reads_words=True
    )
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        tools = PageTools(store, engine, world.outside, now=lambda: world.clock)
        fax = await engine.receive(
            TENANT,
            data=pdf_of(NO_NAME),
            content_type="application/pdf",
            source="upload",
            sender="t",
        )
        for case in await engine.sort(TENANT, fax.id):
            await engine.advance(TENANT, case.id)
        other = await engine.receive(
            TENANT,
            data=pdf_of(NO_NAME),
            content_type="application/pdf",
            source="upload",
            sender="t",
        )
        original_key = fax.file_key
        member = Actor(USER, administrator=False)
        await tools.rotate(TENANT, member, fax.id, page=1, degrees=90)
        _fax_now, new = await tools.split(TENANT, member, fax.id, pages=[3])
        await tools.merge(TENANT, member, fax.id, other_id=other.id)
        fax = await tools.undo(TENANT, member, fax.id)
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        store = intake_store(session)
        versions = await store.fax_versions(TENANT, fax.id)
        assert [(v.number, v.action) for v in versions] == [
            (1, "received"),
            (2, "rotate"),
            (3, "split"),
            (4, "merge"),
            (5, "undo"),
        ]
        assert versions[0].file_key == original_key and versions[4].restores == 3
        assert versions[2].other_fax_id == new.id and versions[1].made_by == USER
        saved = await store.get_fax(TENANT, fax.id)
        assert saved is not None and (saved.file_key, saved.version) == (versions[2].file_key, 5)
        split_off = await store.get_fax(TENANT, new.id)
        assert split_off is not None and split_off.split_from == fax.id
        assert [v.action for v in await store.fax_versions(TENANT, new.id)] == ["split_off"]
        # The undone merge gave the other fax back.
        back = await store.get_fax(TENANT, other.id)
        assert back is not None and back.state != "merged" and back.merged_into is None
        assert original_key in world.files.data


async def test_the_directories_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    admin = Actor(USER, administrator=True)
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        desk = IntakeDesk(store, engine, now=lambda: world.clock)
        # Intake adds the doctor on the fax, then a person finds it by search.
        case = await _fax(engine, TENANT)
        doctors, total = await desk.doctors(TENANT, query="exampleson")
        assert total == 1 and doctors[0].source == "intake" and doctors[0].fax == "5550100199"
        directory = engine.directory
        found = await directory.people_like(TENANT, npi="1999999984", phone="", fax="")
        assert found[0].id == doctors[0].id
        riley = await desk.add_doctor(
            TENANT,
            admin,
            replace(doctors[0], first_name="Riley", last_name="Fixture_%", npi="1234567893"),
        )
        with pytest.raises(ConflictError):
            await desk.add_doctor(TENANT, admin, replace(riley, first_name="Other"))
        assert (await desk.doctors(TENANT, query="fixture_%"))[1] == 1
        assert (await desk.doctors(TENANT, query="fixture_x"))[1] == 0
        assert [d.last_name for d in (await desk.doctors(TENANT, query="0100199"))[0]] == [
            "Exampleson",
            "Fixture_%",
        ]
        await desk.set_doctor_active(TENANT, admin, riley.id, False)
        assert (await desk.doctors(TENANT))[1] == 1
        assert (await desk.doctors(TENANT, include_inactive=True, limit=1, offset=1))[0][0].id == (
            riley.id
        )
        facility = await desk.add_facility(
            TENANT, admin, Facility(UUID(int=0), TENANT, "Sample Sleep Center", NOW, NOW)
        )
        places = await directory.places_like(TENANT, npi="", name="sample sleep center", fax="")
        assert places[0].id == facility.id
        await desk.save_payers(
            TENANT,
            admin,
            [replace(world.payer_list[0], phone="5550100500", active=True)],
        )
        assert (await payer_service(session).all(TENANT))[0].phone == "5550100500"
        order = await store.get_order(TENANT, case.order_id)  # pyright: ignore[reportArgumentType]
        assert order is not None and order.extras.doctor_id == str(doctors[0].id)
        await session.commit()


async def test_the_source_fax_of_filed_pages_and_the_link_setting_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        agent = await store.agent(TENANT)
        assert agent is not None and agent.settings.patient_link_days == 30
        await store.save_agent(
            replace(agent, settings=replace(agent.settings, patient_link_days=7))
        )
        first = await _fax(engine, TENANT, CPAP_FAX.replace("   Length of need: 99", ""))
        text_two = CPAP_FAX.replace("Length of need: 99", "Length of need: 13")
        second = await _fax(engine, TENANT, text_two)
        assert second.filed_on == first.order_id
        await session.commit()

        kept = await store.get_case(TENANT, first.id)
        assert kept is not None
        filed = [d for d in kept.documents if d.fax_id is not None]
        assert filed and all(d.fax_id == second.fax_id for d in filed)
        assert all(d.fax_id is None for d in kept.documents if d not in filed)
        need = next(v for v in kept.values if v.name == "length_of_need")
        assert need.fax_id == second.fax_id
        again = await store.agent(TENANT)
        assert again is not None and again.settings.patient_link_days == 7
        # Stored as before for the order's own pages (kind and pages), with the fax as a
        # third part only for pages filed from another fax. Older rows still read.
        raw = (
            await session.execute(
                text("SELECT documents FROM intake_cases WHERE id = :id"), {"id": first.id}
            )
        ).scalar_one()
        assert any(len(item) == 3 for item in raw) and any(len(item) == 2 for item in raw)


async def test_one_organizations_database_holds_nothing_of_anothers_intake(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        case = await _fax(engine, TENANT)
        await session.commit()
    async with tenant_dbs.session(OTHER) as other:
        store = intake_store(other)
        assert await store.agent(OTHER) is None
        assert await store.get_case(OTHER, case.id) is None
        assert await store.list_cases(OTHER, limit=10) == []
        for table in ("intake_cases", "contacts_people", "orders_orders", "intake_faxes"):
            assert (await other.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0


async def test_work_reads_every_open_case_and_order_details_are_sealed_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        page = CPAP_FAX.split("\f")[0]
        old = await _fax(engine, TENANT, page)
        assert old.state == "waiting" and old.order_id is not None
        finished: list[Case] = []
        for number in range(3):
            world.later(minutes=1)
            other = (
                page.replace("Testa Sampleton", f"Rowan Exampleton{'x' * number}")
                .replace("03/04/1957", f"05/0{number + 1}/1960")
                .replace("ZZT0001234", f"ZZT000990{number}")
            )
            case = await _fax(engine, TENANT, other)
            await store.save_case(replace(case, state="done"))
            finished.append(case)

        work = await store.work_cases(TENANT, finished_limit=2)
        assert [case.id for case in work] == [finished[2].id, finished[1].id, old.id]
        assert {c.id for c in await store.get_cases(TENANT, [old.id, finished[0].id, uuid4()])} == {
            old.id,
            finished[0].id,
        }
        assert await store.get_cases(TENANT, []) == []
        assert [c.id for c in await store.cases_of_faxes(TENANT, [old.fax_id])] == [old.id]
        assert {c.id for c in await store.compliance_cases(TENANT)} >= {old.id}

        # The order's diagnoses, notes and instructions are sealed; the order reads back.
        order = await store.get_order(TENANT, old.order_id)
        assert order is not None and order.items[0].diagnoses
        order = replace(
            order,
            items=(replace(order.items[0], notes="Fixture item note"), *order.items[1:]),
            extras=replace(order.extras, delivery_instructions="Fixture side door"),
        )
        await store.save_order(order)
        assert await store.get_order(TENANT, order.id) == order
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        plain = (
            await session.execute(
                text(
                    "SELECT o.items_before_seal::text || o.details_before_seal::text"
                    " || (SELECT string_agg(i::text, '') FROM orders_items i"
                    " WHERE i.order_id = o.id), o.medical_sealed FROM orders_orders o"
                    " WHERE o.id = :id"
                ),
                {"id": order.id},
            )
        ).one()
        for secret in ("Fixture", *order.items[0].diagnoses):
            assert secret not in plain[0]
            assert secret.encode() not in bytes(plain[1])
        # An order saved before sealing keeps them in the plain columns and still reads.
        await session.execute(
            text(
                "UPDATE orders_orders SET medical_sealed = NULL,"
                " items_before_seal = CAST(:items AS jsonb),"
                " details_before_seal = CAST(:details AS jsonb) WHERE id = :id"
            ),
            {
                "id": order.id,
                "items": json.dumps([asdict(item) for item in order.items]),
                "details": json.dumps(asdict(order.extras)),
            },
        )
        await session.commit()
        indexes = set(
            (
                await session.execute(
                    text(
                        "SELECT indexname FROM pg_indexes"
                        " WHERE tablename LIKE 'intake_%' OR tablename LIKE 'orders_%'"
                    )
                )
            )
            .scalars()
            .all()
        )
        # The order indexes moved with the orders (t_0025), the message ones with the
        # messages (t_0027); the expiry one is Intake's.
        assert {
            "orders_orders_recent_idx",
            "intake_order_facts_expiring_idx",
            "intake_cases_fax_idx",
        } <= indexes
        keys = {
            str(name): bool(valid)
            for name, valid in await session.execute(
                text(
                    "SELECT conname, convalidated FROM pg_constraint"
                    " WHERE conname LIKE 'intake_%_case_fk'"
                )
            )
        }
        # The authorizations' keys to the cases went with them to coverage (t_0023), the
        # messages' key was dropped when they moved to messaging (t_0027), and the
        # appointments' when they moved to scheduling (t_0031), and the payments' when they
        # moved to billing as payment requests (t_0037).
        assert len(keys) == 1 and all(keys.values())
        with pytest.raises(DBAPIError, match="intake_signatures_case_fk"):
            await session.execute(
                text(
                    "INSERT INTO intake_signatures (id, tenant_id, case_id, document,"
                    " version_hash, signed_at, record_sealed) VALUES (:id, :tenant, :case,"
                    " 'privacy_notice', 'x', now(), 'x')"
                ),
                {"id": uuid4(), "tenant": TENANT, "case": uuid4()},
            )
        await session.rollback()

    async with tenant_dbs.session(TENANT) as session:
        assert await intake_store(session).get_order(TENANT, order.id) == order


async def test_link_tries_and_a_setup_time_are_held_one_request_at_a_time(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        case = await _fax(engine, TENANT)
        await session.commit()
    async with tenant_dbs.session(TENANT) as first, tenant_dbs.session(TENANT) as second:
        mine, theirs = intake_store(first), intake_store(second)
        guard = await mine.link_guard(TENANT, case.id)
        assert (guard.wrong, guard.blocked, guard.feedback_at) == (0, False, None)
        # A second request for the same order waits for the first.
        await second.execute(text("SET LOCAL lock_timeout = '200ms'"))
        with pytest.raises(DBAPIError):
            await theirs.link_guard(TENANT, case.id)
        await second.rollback()
        await mine.save_link_guard(
            replace(guard, wrong=3, today=8, blocked=True, day_started=NOW, feedback_at=NOW)
        )
        await first.commit()
        seen = await theirs.link_guard(TENANT, case.id)
        assert (seen.wrong, seen.today, seen.blocked, seen.feedback_at) == (3, 8, True, NOW)
        await theirs.clear_link_tries(TENANT, case.id)
        await second.commit()
        cleared = await mine.link_guard(TENANT, case.id)
        # Staff sending a new link clears the tries, not the rating.
        assert (cleared.wrong, cleared.today, cleared.blocked) == (0, 0, False)
        assert cleared.day_started is None and cleared.feedback_at == NOW
        await first.commit()

        # One setup time: the second request waits; another time does not.
        await mine.lock_slot(TENANT, NOW)
        await second.execute(text("SET LOCAL lock_timeout = '200ms'"))
        await theirs.lock_slot(TENANT, NOW + timedelta(hours=1))
        with pytest.raises(DBAPIError):
            await theirs.lock_slot(TENANT, NOW)
        await second.rollback()
        await first.commit()
        await theirs.lock_slot(TENANT, NOW)
        await second.commit()


async def test_lcd_references_drafts_and_rule_blocks_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """The LCD reference (t_0049) is kept per organization and replaced by a newer load;
    the Medicare drafts are added once, as drafts; a case keeps its rule blocks sealed."""
    _tenants(admin_engine, tenant_dbs)
    world = World()
    admin = Actor(USER, administrator=True)
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        desk = QualificationRules(store, rule_service(session), now=lambda: world.clock)
        sample = Lcd("L33718", "Sample PAP policy", 14, "2026-01-05", ("Sample",), ("E0601",))
        done = await desk.refresh(TENANT, [sample, replace(sample, lcd_id="L39999", hcpcs=("J1",))])
        assert done.kept == 1
        await desk.refresh(TENANT, [replace(sample, version=15, text="Newer sample text")])
        kept = await store.lcd_references(TENANT)
        assert [(lcd.lcd_id, lcd.version, lcd.text) for lcd in kept] == [
            ("L33718", 15, "Newer sample text")
        ]
        added = await desk.add_medicare_drafts(TENANT, admin)
        assert {rule_set.state for rule_set in added} == {"draft"}
        assert await desk.add_medicare_drafts(TENANT, admin) == []
        pap = next(r for r in added if r.body["lcd"]["id"] == "L33718")
        assert pap.body["lcd"]["version"] == 15
        # A client rule set with an "any of these" block, then a case qualified by it.
        await store.save_rule_set(
            TENANT,
            RuleSet(
                id=UUID(int=77),
                source="client",
                hcpcs="E0601",
                payer_id="",
                version=1,
                requirements=(),
                tree=Group(
                    "all",
                    (
                        Group(
                            "any",
                            (
                                Requirement("document", "study", "The sleep study"),
                                Requirement("document", "prescription", "A prescription"),
                            ),
                        ),
                    ),
                ),
            ),
            by=USER,
        )
        case = await _fax(engine, TENANT)
        await session.commit()
        again = await store.get_case(TENANT, case.id)
        assert again is not None and again.rule_trees == case.rule_trees
        assert any(tree.root.children[0].mode == "any" for tree in again.rule_trees)
        raw = (
            await session.execute(
                text("SELECT count(*) FROM intake_lcd_references WHERE tenant_id = :t"),
                {"t": TENANT},
            )
        ).scalar_one()
        assert raw == 1


async def test_order_kinds_and_newer_medicare_drafts_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """W4 (P28): an organization with an approved first-edition draft gets the newer edition
    as a new draft version, the approved one unchanged; an order's replacement type and its
    "a person decides" flag are kept in the shared order's details. No migration."""
    from connect.modules.intake.domain.lcd import LcdCitation
    from connect.modules.intake.domain.lcd_seeds import SEED_NOTICE, SEEDS, edition_of
    from connect.modules.intake.domain.rules import rule_body, tree_of
    from connect.modules.rules.domain.rules import Actor as RuleActor

    _tenants(admin_engine, tenant_dbs)
    world = World()
    admin = Actor(USER, administrator=True)
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        rules = rule_service(session)
        desk = QualificationRules(store, rules, now=lambda: world.clock)
        pap = SEEDS[0]
        first = rule_body(
            Group("all", (Requirement("document", "prescription", "A signed order"),)),
            codes=pap.codes,
            lcd=LcdCitation(pap.lcd.id, None, pap.lcd.title),
            notice=SEED_NOTICE,
        )
        person = RuleActor.person(USER)
        old = await rules.draft(
            TENANT, person, "intake", "qualification_base", {"item_code": "E0601"}, first
        )
        approved = await rules.approve(TENANT, person, old.id)
        added = await desk.add_medicare_drafts(TENANT, admin)
        assert len(added) == len(SEEDS)
        newer = next(r for r in added if r.scope == {"item_code": "E0601"})
        assert (newer.state, newer.version) == ("draft", 2)
        assert edition_of(tree_of(newer.body)) == 2
        assert await desk.add_medicare_drafts(TENANT, admin) == []
        kept = await rules.get(TENANT, approved.id)
        assert kept is not None and (kept.state, kept.body) == ("approved", approved.body)

        case = await _fax(engine, TENANT)
        assert case.order_id is not None
        order = await store.get_order(TENANT, case.order_id)
        assert order is not None and order.kind == "new_setup"
        changed = replace(
            order,
            new_setup=False,
            extras=replace(order.extras, type_kind="replacement", type_review=True),
        )
        await store.save_order(changed)
        await session.commit()
        again = await store.get_order(TENANT, case.order_id)
        assert again is not None
        assert (again.kind, again.extras.type_review, again.new_setup) == (
            "replacement",
            True,
            False,
        )


async def test_the_inbox_cover_note_copies_and_queues_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """The inbox (t_0050): the email's cover note sealed, a near copy found by its
    fingerprint and set aside with the state `copy`, and a records request in its queue,
    searchable."""
    from connect.modules.intake.application.inbox import InboxQuery

    _tenants(admin_engine, tenant_dbs)
    world = World()
    records = "MEDICAL RECORDS REQUEST\nPatient: Testa Sampleton\n"
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        desk = IntakeDesk(store, engine, now=lambda: world.clock)
        first = await engine.receive(
            TENANT,
            data=records.encode(),
            content_type="text/plain",
            source="email",
            sender="5550102000 (fax@service.test)",
            subject="Fax from Oak Clinic",
            cover_note="Records for the audit",
        )
        cases = await engine.sort(TENANT, first.id)
        assert [(c.kind, c.reason) for c in cases] == [("records_request", "inbox_document")]
        world.later(hours=1)
        second = await engine.receive(
            TENANT,
            data=(records + "\n").encode(),
            content_type="text/plain",
            source="email",
            sender="5550102000 (fax@service.test)",
        )
        assert await engine.sort(TENANT, second.id) == []
        await session.commit()

        kept = await store.get_fax(TENANT, first.id)
        assert kept is not None and kept.cover_note == "Records for the audit"
        copy = await store.get_fax(TENANT, second.id)
        assert copy is not None and (copy.state, copy.copy_of) == ("copy", first.id)
        raw = (
            await session.execute(
                text("SELECT cover_sealed FROM intake_faxes WHERE id = :id"), {"id": first.id}
            )
        ).scalar_one()
        assert raw is not None and b"audit" not in bytes(raw)
        page = await desk.inbox.list(TENANT, InboxQuery(text="oak clinic"))
        assert [entry.fax.id for entry in page.entries] == [first.id]
        assert page.entries[0].outcome == "Sent to Records requests"
        released = await desk.inbox.not_a_copy(TENANT, second.id)
        assert len(released) == 1
        await session.commit()
        again = await store.get_fax(TENANT, second.id)
        assert again is not None and again.copy_cleared and again.state == "sorted"


async def test_the_board_searches_by_fingerprint_and_reads_orders_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        case = await _fax(engine, TENANT, CPAP_FAX)
        await session.commit()
        assert case.order_id is not None and case.patient_id is not None

        [order] = await store.get_orders(TENANT, [case.order_id, UUID(int=1)])
        assert order.id == case.order_id
        assert await store.get_orders(TENANT, []) == []

        # The order no longer carries the name: the patient is found by the contacts
        # fingerprints, never by reading every contact.
        saved = await store.get_case(TENANT, case.id)
        assert saved is not None
        blank = tuple(
            replace(value, value="", raw="") if value.name.startswith("patient_") else value
            for value in saved.values
        )
        await store.save_case(replace(saved, values=blank))
        await session.commit()

        board = OrderBoard(store, engine, now=lambda: world.clock)

        async def shown(search: str) -> set[UUID]:
            view = await board.view(TENANT, USER, clean_filter(search=search))
            return {card.case.id for column in view.columns for card in column.cards}

        assert await shown("Sampleton") == {case.id}
        assert await shown("Testa 03/04/1957") == {case.id}
        assert await shown("Nobody") == set()
        assert await shown(case.number) == {case.id}
        view = await board.view(TENANT, USER, clean_filter(payers=["SHP01"]))
        assert [card.case.id for column in view.columns for card in column.cards] == [case.id]
        card = next(c for column in view.columns for c in column.cards)
        assert card.total > card.done > 0


async def test_the_checks_run_and_same_or_similar_on_the_patients_file_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        # No signature: an Rx item that stops the order (the length of need only warns).
        case = await _fax(engine, TENANT, CPAP_FAX.replace("Signature: Pat Exampleson   ", ""))
        await session.commit()
        kept = await store.get_case(TENANT, case.id)
        assert kept is not None and kept.checks_run is not None
        # The run reads back sealed: the matrix, the versions and the Rx items.
        assert kept.checks_run == case.checks_run
        assert kept.checks_run.matrix == "New setup x Sample Health Plan x E0601, E0562"
        assert kept.missing == ("Rx: practitioner signature missing",)
        row = (
            await session.execute(
                text("SELECT values_sealed::text FROM intake_cases WHERE id = :id"),
                {"id": case.id},
            )
        ).scalar_one()
        assert "practitioner signature" not in row.casefold()
        # Same or Similar ran ahead while waiting for the doctor: on the case and the file.
        assert kept.same_similar_check is not None
        assert kept.same_similar_check.source == "Simulator"
        assert case.patient_id is not None
        on_file = await engine.patients.same_similar(TENANT, case.patient_id)
        assert [r.case_number for r in on_file] == [case.number]
        again = await engine.recheck(TENANT, case.id, by=USER)
        assert again.checks_run is not None and again.checks_run.by_person
        await session.commit()


async def test_a_manager_reopens_a_finished_order_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """W2 (1 December 2026): the shared order moves from completed back to open, its closing
    time is read from the order's last status change, the reason is a sealed note, and the
    audit entry holds ids and the reason's length only."""
    _tenants(admin_engine, tenant_dbs)
    world = World()
    reason = "Chart notes for Testa Sampleton came late"
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        case = await _fax(engine, TENANT)
        assert case.order_id is not None
        order = await store.get_order(TENANT, case.order_id)
        assert order is not None and order.closed_at is None
        await store.save_order(replace(order, state="done"))
        await store.save_case(replace(case, stage="done", state="done"))
        done = await store.get_order(TENANT, case.order_id)
        assert done is not None and done.state == "done" and done.closed_at is not None
        desk = IntakeDesk(store, engine, files=world.files)
        queues = QueueDesk(store, engine, desk, audit=SqlAuditLog(session))
        reopened = await queues.reopen(
            TENANT, Actor(USER, administrator=True), case.order_id, reason=reason
        )
        assert reopened.order.state == "open" and reopened.order.closed_at is None
        assert reopened.case is not None and reopened.case.waiting_for == "reopened"
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        status = (
            await session.execute(
                text("SELECT status FROM orders_orders WHERE id = :id"), {"id": case.order_id}
            )
        ).scalar_one()
        assert status == "open"
        row = (
            await session.execute(
                text(
                    "SELECT actor_id, target_type, target_id, detail::text AS detail"
                    " FROM audit_entry WHERE action = 'intake.order.reopened'"
                )
            )
        ).one()
        assert (row.actor_id, row.target_type, row.target_id) == (
            USER,
            "intake_order",
            str(case.order_id),
        )
        assert json.loads(row.detail)["reason_length"] == len(reason)
        assert "Testa" not in row.detail
        words = (
            await session.execute(
                text("SELECT string_agg(text, ' ') FROM intake_activity WHERE case_id = :id"),
                {"id": case.id},
            )
        ).scalar_one()
        assert "reopened order" in words and "Testa" not in words


async def test_the_status_days_and_a_recorded_same_or_similar_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """P31 (1 December 2026): the Renewal due / Expiring days are saved with the settings;
    a Same or Similar result a person recorded is kept sealed on the case and on the
    patient's file, with who recorded it."""
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        agent = await store.agent(TENANT)
        assert agent is not None and agent.settings.compliance_due_days == 14
        await store.save_agent(
            replace(agent, settings=replace(agent.settings, compliance_due_days=21))
        )
        case = await _fax(engine, TENANT, CPAP_FAX.replace("Signature: Pat Exampleson   ", ""))
        await session.commit()
        typed = ManualSameSimilar(
            source="portal",
            checked_at=world.clock - timedelta(hours=1),
            codes=("E0601",),
            years=5,
            similar_found=False,
            reference="REF-DB-1",
            note="Checked on the portal by Testa Sampleton",
        )
        result = manual_result(
            typed, now=world.clock, by=USER, by_name="Sample Manager", case_number=""
        )
        await engine.record_same_similar(TENANT, case.id, result, by=USER)
        await session.commit()
        again = await store.agent(TENANT)
        assert again is not None and again.settings.compliance_due_days == 21
        kept = await store.get_case(TENANT, case.id)
        assert kept is not None and kept.same_similar_check is not None
        assert kept.same_similar_check.recorded_by == "Sample Manager"
        assert kept.same_similar_check.source == "A portal"
        assert case.patient_id is not None
        on_file = await engine.patients.same_similar(TENANT, case.patient_id)
        # Newest check first by its time: the person checked an hour before the automatic one.
        assert kept.same_similar_check in on_file and len(on_file) == 2
        row = (
            await session.execute(
                text("SELECT values_sealed::text FROM intake_cases WHERE id = :id"),
                {"id": case.id},
            )
        ).scalar_one()
        assert "sampleton" not in row.casefold() and "ref-db-1" not in row.casefold()
