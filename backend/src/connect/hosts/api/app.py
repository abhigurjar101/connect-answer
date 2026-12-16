"""FastAPI application factory."""

from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from connect.ai.agents.api import router as ai_agents_router
from connect.ai.copilot.api import router as copilot_router
from connect.ai.metering.api import router as ai_usage_router
from connect.ai.metering.api import staff_router as ai_usage_staff_router
from connect.composition.ai.agents import build_agents_runtime
from connect.composition.ai.copilot import brain_recall, build_copilot_runtime
from connect.composition.ai.wiring import build_writer, concierge_model, running_usage_meter
from connect.composition.billing.payments import (
    audit_recorder,
    build_payments,
    has_employee,
    member_role_for,
    setup_check,
)
from connect.composition.billing.wiring import build_billing_runtime
from connect.composition.chat.wiring import build_chat_runtime
from connect.composition.compliance.wiring import build_compliance_runtime
from connect.composition.contacts.wiring import build_contacts_runtime
from connect.composition.coverage.eligibility import build_eligibility_runtime
from connect.composition.coverage.wiring import build_coverage_runtime
from connect.composition.crm.wiring import build_crm_runtime
from connect.composition.directory.wiring import build_directory_runtime
from connect.composition.documents.wiring import build_documents_runtime
from connect.composition.identity.sign_in_codes import build_code_sender, build_pin_gate
from connect.composition.importing.wiring import build_importing_runtime
from connect.composition.intake.browser import browser_agents_runtime
from connect.composition.intake.connections import connections_runtime
from connect.composition.intake.wiring import build_intake_runtime
from connect.composition.integrations.admin import (
    build_mailbox_runtime as build_integration_mailboxes,
)
from connect.composition.integrations.admin import running_call_log
from connect.composition.integrations.emr import build_emr_runtime
from connect.composition.integrations.partner_api import router as partner_products_router
from connect.composition.integrations.wiring import build_integrations_runtime
from connect.composition.inventory.wiring import build_inventory_runtime
from connect.composition.knowledge.wiring import build_knowledge_runtime
from connect.composition.loader.wiring import build_loader_runtime
from connect.composition.messaging.email import build_email_sender
from connect.composition.messaging.library import build_library_runtime
from connect.composition.messaging.mail import build_microsoft_mail
from connect.composition.messaging.replies import reply_routers
from connect.composition.messaging.staff_mailbox import (
    build_mailbox_runtime as build_staff_mailboxes,
)
from connect.composition.messaging.wiring import build_messaging_runtime
from connect.composition.orders.desk import build_order_desk_runtime
from connect.composition.orders.fulfilment import build_fulfilment_runtime
from connect.composition.orders.order_types import build_order_types_runtime
from connect.composition.orders.wiring import build_orders_runtime
from connect.composition.payables.wiring import build_payables_runtime
from connect.composition.portal.pro import build_pro_runtime
from connect.composition.portal.referral import build_referral_runtime
from connect.composition.portal.video import build_video_runtime
from connect.composition.portal.wiring import build_portal_runtime
from connect.composition.reference.wiring import build_reference_runtime
from connect.composition.reporting.wiring import build_reporting_runtime
from connect.composition.resupply.wiring import (
    build_resupply_employee_runtime,
    build_resupply_runtime,
)
from connect.composition.rules.wiring import build_rules_runtime
from connect.composition.scheduling.routes import build_scheduling_runtime
from connect.composition.tenants.healthcare_setup import ModuleSetupCounts
from connect.composition.workflows.wiring import build_workflows_runtime
from connect.composition.workqueue.item_responders import configure as configure_item_responders
from connect.composition.workqueue.wiring import build_workqueue_runtime
from connect.hosts.api.errors import install_error_handlers
from connect.hosts.api.health import readiness
from connect.hosts.api.health import router as health_router
from connect.integrations.email.google import GoogleMailClient
from connect.integrations.telephony.vapi.client import VapiVoiceAgent
from connect.integrations.web.pages import SafePageReader
from connect.modules.billing.api.card_routes import router as billing_card_router
from connect.modules.billing.api.claims_routes import router as billing_claims_router
from connect.modules.billing.api.coding_routes import router as billing_coding_router
from connect.modules.billing.api.depth_routes import router as billing_depth_router
from connect.modules.billing.api.edi_routes import router as billing_edi_router
from connect.modules.billing.api.extras_routes import router as billing_extras_router
from connect.modules.billing.api.governance_routes import router as billing_governance_router
from connect.modules.billing.api.medicare_zip_routes import router as billing_medicare_zip_router
from connect.modules.billing.api.payment_routes import public_router as billing_public_router
from connect.modules.billing.api.payment_routes import router as billing_payment_router
from connect.modules.billing.api.pricing_routes import router as billing_pricing_router
from connect.modules.billing.api.remittance_routes import router as billing_remittance_router
from connect.modules.billing.api.revenue_routes import router as billing_revenue_router
from connect.modules.billing.api.statement_routes import router as billing_statement_router
from connect.modules.billing.api.switch_routes import router as billing_switch_router
from connect.modules.billing.api.work_routes import router as billing_work_router
from connect.modules.chat.api.extras_routes import guest_extras_router as chat_guest_extras_router
from connect.modules.chat.api.extras_routes import router as chat_extras_router
from connect.modules.chat.api.extras_routes import widget_router as chat_widget_router
from connect.modules.chat.api.public_routes import guest_router as chat_guest_router
from connect.modules.chat.api.routes import bell_router
from connect.modules.chat.api.routes import router as chat_router
from connect.modules.compliance.api.routes import router as compliance_router
from connect.modules.concierge.api.dependencies import ConciergeHandlers, build_handlers
from connect.modules.concierge.api.routes import router as concierge_router
from connect.modules.concierge.infrastructure.email_notifier import EmailLeadNotifier
from connect.modules.concierge.infrastructure.lead_store import SqlLeadStore
from connect.modules.concierge.infrastructure.voice_call_log import SqlVoiceCallLog
from connect.modules.contacts.api.consent_routes import router as contacts_consent_router
from connect.modules.contacts.api.record_routes import router as contacts_record_router
from connect.modules.contacts.api.retention_routes import router as contacts_retention_router
from connect.modules.contacts.api.routes import router as contacts_router
from connect.modules.coverage.api.eligibility_payer_routes import (
    router as eligibility_payer_settings_router,
)
from connect.modules.coverage.api.eligibility_routes import router as eligibility_router
from connect.modules.coverage.api.master_routes import router as coverage_master_router
from connect.modules.coverage.api.plan_routes import router as coverage_plan_router
from connect.modules.coverage.api.records_routes import router as coverage_records_router
from connect.modules.coverage.api.routes import router as coverage_router
from connect.modules.crm.api.detail_routes import router as crm_detail_router
from connect.modules.crm.api.opportunity_routes import router as crm_opportunity_router
from connect.modules.crm.api.routes import router as crm_router
from connect.modules.directory.api.routes import router as directory_router
from connect.modules.documents.api.routes import router as documents_router
from connect.modules.identity.api.admin_routes import router as people_admin_router
from connect.modules.identity.api.api_account_routes import router as api_accounts_router
from connect.modules.identity.api.api_account_routes import (
    token_router as partner_token_router,
)
from connect.modules.identity.api.dependencies import IdentityRuntime, sign_in_policy
from connect.modules.identity.api.mfa_routes import router as mfa_router
from connect.modules.identity.api.passkey_routes import router as passkey_router
from connect.modules.identity.api.preference_routes import router as preference_router
from connect.modules.identity.api.routes import router as identity_router
from connect.modules.identity.api.sign_in_routes import router as sign_in_methods_router
from connect.modules.identity.infrastructure.passwords import Argon2PasswordHasher
from connect.modules.identity.infrastructure.people import SqlPeopleDirectory
from connect.modules.identity.infrastructure.token_resolver import SqlTokenPrincipalResolver
from connect.modules.importing.api.routes import router as importing_router
from connect.modules.intake.api.accuracy_routes import router as intake_accuracy_router
from connect.modules.intake.api.board_view_routes import router as intake_board_views_router
from connect.modules.intake.api.browser_agent_routes import router as intake_browser_router
from connect.modules.intake.api.call_routes import router as intake_calls_router
from connect.modules.intake.api.checks_routes import router as intake_checks_router
from connect.modules.intake.api.configured_checks_routes import (
    router as intake_configured_checks_router,
)
from connect.modules.intake.api.connection_routes import router as intake_connections_router
from connect.modules.intake.api.document_routes import router as intake_documents_router
from connect.modules.intake.api.endpoint_routes import router as intake_endpoint_router
from connect.modules.intake.api.match_routes import router as intake_match_router
from connect.modules.intake.api.numbers_routes import router as intake_numbers_router
from connect.modules.intake.api.process_routes import router as intake_process_router
from connect.modules.intake.api.qualification_routes import (
    router as intake_qualification_router,
)
from connect.modules.intake.api.quality_routes import router as intake_quality_router
from connect.modules.intake.api.queue_routes import router as intake_queues_router
from connect.modules.intake.api.ready_routes import router as intake_ready_router
from connect.modules.intake.api.referral_portal_routes import (
    public_router as referral_portal_public_router,
)
from connect.modules.intake.api.referral_portal_routes import (
    router as referral_portal_router,
)
from connect.modules.intake.api.referral_routes import router as intake_referral_router
from connect.modules.intake.api.routes import public_router as intake_public_router
from connect.modules.intake.api.routes import router as intake_router
from connect.modules.integrations.api.call_log_routes import router as integration_log_router
from connect.modules.integrations.api.call_log_routes import (
    staff_router as integration_log_staff_router,
)
from connect.modules.integrations.api.emr_routes import router as integrations_emr_router
from connect.modules.integrations.api.hl7_routes import public_router as hl7_public_router
from connect.modules.integrations.api.mailbox_routes import router as integrations_mailbox_router
from connect.modules.integrations.api.routes import router as integrations_router
from connect.modules.inventory.api.insight_routes import router as inventory_insight_router
from connect.modules.inventory.api.product_routes import router as inventory_product_router
from connect.modules.inventory.api.routes import router as inventory_router
from connect.modules.inventory.api.transfer_routes import router as inventory_transfer_router
from connect.modules.knowledge.api.routes import router as knowledge_router
from connect.modules.knowledge.api.staff_routes import router as knowledge_staff_router
from connect.modules.loader.api.routes import router as loader_staff_router
from connect.modules.messaging.api.library_routes import router as messaging_library_router
from connect.modules.messaging.api.mailbox_routes import router as mailbox_router
from connect.modules.messaging.api.recipient_routes import router as recipient_check_router
from connect.modules.messaging.api.routes import router as messaging_router
from connect.modules.messaging.api.template_version_routes import (
    router as messaging_template_versions_router,
)
from connect.modules.messaging.api.webhook_routes import public_router as messaging_public_router
from connect.modules.orders.api.action_routes import router as order_actions_router
from connect.modules.orders.api.address_routes import router as address_router
from connect.modules.orders.api.cmn_routes import router as order_cmn_router
from connect.modules.orders.api.delivery_routes import router as delivery_router
from connect.modules.orders.api.desk_routes import router as order_desk_router
from connect.modules.orders.api.entry_routes import router as order_entry_router
from connect.modules.orders.api.fulfilment_routes import router as fulfilment_router
from connect.modules.orders.api.grid_routes import router as order_grid_router
from connect.modules.orders.api.paperwork_routes import router as paperwork_router
from connect.modules.orders.api.routes import router as orders_router
from connect.modules.orders.api.safety_routes import router as order_safety_router
from connect.modules.orders.api.shipment_routes import router as shipment_router
from connect.modules.orders.api.type_profile_routes import router as order_type_profiles_router
from connect.modules.orders.api.type_routes import router as order_types_router
from connect.modules.orders.api.type_version_routes import router as order_type_versions_router
from connect.modules.outreach.api.brain_routes import router as outreach_brain_router
from connect.modules.outreach.api.campaign_routes import router as outreach_campaign_router
from connect.modules.outreach.api.conversation_routes import (
    router as outreach_conversation_router,
)
from connect.modules.outreach.api.dependencies import OutreachRuntime
from connect.modules.outreach.api.email_routes import router as outreach_email_router
from connect.modules.outreach.api.import_routes import router as outreach_import_router
from connect.modules.outreach.api.mailbox_routes import public_router as outreach_public_router
from connect.modules.outreach.api.mailbox_routes import router as outreach_mailbox_router
from connect.modules.outreach.api.reply_routes import router as outreach_reply_router
from connect.modules.outreach.api.report_routes import public_router as outreach_track_router
from connect.modules.outreach.api.report_routes import router as outreach_report_router
from connect.modules.outreach.api.routes import router as outreach_router
from connect.modules.outreach.api.scale_routes import (
    public_router as outreach_scale_public_router,
)
from connect.modules.outreach.api.scale_routes import router as outreach_scale_router
from connect.modules.outreach.infrastructure.booking_secrets import (
    SecretStoreBookingSecrets,
)
from connect.modules.outreach.infrastructure.dns import DnsTxtLookup
from connect.modules.payables.api.detail_routes import router as payables_detail_router
from connect.modules.payables.api.invoice_routes import router as payables_invoice_router
from connect.modules.payables.api.purchase_routes import router as payables_purchase_router
from connect.modules.payables.api.routes import router as payables_router
from connect.modules.plans.api.dependencies import PlansRuntime
from connect.modules.plans.api.routes import client_router as billing_client_router
from connect.modules.plans.api.routes import employees_router
from connect.modules.plans.api.routes import staff_router as billing_staff_router
from connect.modules.portal.api.pro_public_routes import pro_public_router
from connect.modules.portal.api.pro_routes import router as pro_portal_router
from connect.modules.portal.api.public_routes import link_router as secure_link_router
from connect.modules.portal.api.public_routes import public_router as portal_public_router
from connect.modules.portal.api.routes import router as portal_router
from connect.modules.portal.api.video_routes import public_router as video_public_router
from connect.modules.portal.api.video_routes import router as video_router
from connect.modules.reference.api.code_routes import router as reference_code_router
from connect.modules.reference.api.crosswalk_routes import router as reference_crosswalk_router
from connect.modules.reference.api.icd_routes import router as reference_icd_router
from connect.modules.reference.api.records_routes import router as reference_records_router
from connect.modules.reference.api.routes import router as reference_router
from connect.modules.reporting.api.routes import router as reporting_router
from connect.modules.resupply.api.employee_routes import router as resupply_employee_router
from connect.modules.resupply.api.public_routes import public_router as resupply_public_router
from connect.modules.resupply.api.routes import router as resupply_router
from connect.modules.rules.api.check_routes import router as rules_checks_router
from connect.modules.rules.api.list_routes import router as rules_lists_router
from connect.modules.rules.api.routes import router as rules_router
from connect.modules.rules.api.run_routes import router as rules_runs_router
from connect.modules.scheduling.api.route_routes import router as scheduling_route_router
from connect.modules.scheduling.api.routes import router as scheduling_router
from connect.modules.tenants.api.audit_routes import router as audit_trail_router
from connect.modules.tenants.api.branding_routes import (
    public_router as organization_link_public_router,
)
from connect.modules.tenants.api.branding_routes import router as organization_look_router
from connect.modules.tenants.api.roles_routes import router as tenant_roles_router
from connect.modules.tenants.api.routes import router as tenant_router
from connect.modules.tenants.api.setup_dependencies import TenantRuntime
from connect.modules.tenants.api.setup_routes import router as tenant_setup_router
from connect.modules.tenants.api.staff_routes import router as staff_router
from connect.modules.tenants.api.support_access_routes import router as support_access_router
from connect.modules.tenants.api.support_access_routes import (
    staff_router as support_access_staff_router,
)
from connect.modules.tenants.infrastructure.invitation_desk import SqlInvitationDesk
from connect.modules.tenants.infrastructure.registrar import SqlOrganizationRegistrar
from connect.modules.tenants.infrastructure.staff_repository import SqlAuditLog as StaffAuditLog
from connect.modules.tenants.infrastructure.staff_repository import (
    SqlOrganizationInvitationDesk,
    SqlTenantCatalog,
)
from connect.modules.workflows.api.routes import router as workflows_router
from connect.modules.workflows.api.run_routes import router as workflow_runs_router
from connect.modules.workqueue.api.organize_routes import router as workqueue_organize_router
from connect.modules.workqueue.api.routes import router as workqueue_router
from connect.platform.auth.hydra import HydraTokenVerifier
from connect.platform.cache import get_cache, set_cache
from connect.platform.common.ids import new_id
from connect.platform.config.settings import Settings, load_settings
from connect.platform.http_guard import HttpGuard
from connect.platform.jobs.routes import router as jobs_staff_router
from connect.platform.locks.routes import router as edit_locks_router
from connect.platform.mobile.routes import public_router as app_version_public_router
from connect.platform.mobile.routes import router as app_version_staff_router
from connect.platform.observability.logging import configure_logging
from connect.platform.observability.telemetry import configure_telemetry
from connect.platform.persistence.databases import get_databases, set_databases
from connect.platform.persistence.engine import get_platform_sessionmaker
from connect.platform.security.secrets import build_secret_box


class RequestIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = request.headers.get("x-request-id") or str(new_id())
        structlog.contextvars.bind_contextvars(request_id=request_id)
        try:
            response = await call_next(request)
        finally:
            structlog.contextvars.clear_contextvars()
        response.headers["x-request-id"] = request_id
        return response


def concierge_handlers(settings: Settings) -> ConciergeHandlers:
    """Build the public concierge once per process. Its limits live in memory."""
    voice_agent = VapiVoiceAgent(
        api_key=settings.vapi_api_key,
        assistant_id=settings.vapi_concierge_assistant_id,
        phone_number_id=settings.vapi_phone_number_id,
    )
    return build_handlers(
        model=concierge_model(settings),
        notifier=EmailLeadNotifier(
            sender=build_email_sender(settings),
            to=settings.concierge_leads_to,
        ),
        voice_agent=voice_agent if voice_agent.configured else None,
        voice_log=SqlVoiceCallLog(get_platform_sessionmaker(settings))
        if voice_agent.configured
        else None,
        voice_daily_cap=settings.voice_call_daily_cap,
        voice_number_cooldown=timedelta(hours=settings.voice_call_number_cooldown_hours),
        lead_store=SqlLeadStore(get_platform_sessionmaker(settings)),
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or load_settings()
    configure_logging(resolved)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        # The shared cache (D44); without CONNECT_CACHE_URL every read goes to the database.
        get_cache(resolved)
        # AI employees' model calls are counted; the meter writes them as it goes.
        async with running_usage_meter(resolved), running_call_log(resolved):
            yield
        # Engines and the cache pool belong to this event loop: close them with it.
        await set_databases(None)
        await set_cache(None)

    app = FastAPI(title="Connect Answer AI", version="0.1.0", lifespan=lifespan)
    configure_telemetry(resolved, app)
    app.state.settings = resolved
    app.state.concierge = concierge_handlers(resolved)
    identity = IdentityRuntime(
        hasher=Argon2PasswordHasher(),
        policy=sign_in_policy(resolved),
        registrar=SqlOrganizationRegistrar,
        invitation_desk=SqlInvitationDesk,
        organization_invitation_desk=SqlOrganizationInvitationDesk,
    )
    app.state.identity = identity
    # One-time sign-in codes and the digital PIN check (final parity).
    app.state.sign_in_code_sender = build_code_sender(resolved)
    app.state.digital_pin_gate = build_pin_gate(resolved, identity.hasher)
    app.state.tenants = TenantRuntime(
        people_directory=SqlPeopleDirectory, healthcare_setup=ModuleSetupCounts
    )
    # Staff work on the platform database (AI usage, jobs) is written to the staff audit log.
    app.state.staff_audit = StaffAuditLog
    app.state.plans = PlansRuntime(
        payments=build_payments(resolved),
        card_form_key=resolved.fluidpay_public_key if resolved.fluidpay_api_key else "",
        card_form_url=resolved.fluidpay_base_url,
        tenants=SqlTenantCatalog,
        audit=audit_recorder,
        member_role=member_role_for(get_databases(resolved)),
        setup_complete=setup_check(get_databases(resolved)),
        free_hire_emails=resolved.free_hire_email_set,
    )
    app.state.outreach = OutreachRuntime(
        member_role=member_role_for(get_databases(resolved)),
        has_employee=has_employee,
        google=GoogleMailClient(),
        microsoft=build_microsoft_mail(resolved),
        # Without a real public address Google could not send people back, so the
        # mailbox stays switched off rather than showing a localhost address.
        secrets=build_secret_box(resolved.secret_key if resolved.api_public_url_usable else ""),
        api_public_url=resolved.api_public_url,
        web_base_url=resolved.web_base_url,
        writer=build_writer(resolved),
        pages=SafePageReader(),
        txt=DnsTxtLookup(),
        booking_secrets=SecretStoreBookingSecrets(get_databases(resolved).secrets),
        recall=brain_recall(resolved),
    )
    app.state.intake = build_intake_runtime(resolved, get_databases(resolved))
    app.state.intake_browser = browser_agents_runtime(resolved)
    app.state.intake_connections = connections_runtime(resolved)
    app.state.reference = build_reference_runtime()
    app.state.directory = build_directory_runtime(resolved)
    app.state.contacts = build_contacts_runtime(resolved)
    app.state.coverage = build_coverage_runtime()
    app.state.eligibility = build_eligibility_runtime(resolved)
    app.state.documents = build_documents_runtime(resolved)
    app.state.orders = build_orders_runtime(resolved)
    app.state.fulfilment = build_fulfilment_runtime(resolved)
    app.state.order_desk = build_order_desk_runtime(resolved)
    app.state.order_types = build_order_types_runtime(resolved)
    app.state.workqueue = build_workqueue_runtime()
    app.state.messaging = build_messaging_runtime(resolved, routers=reply_routers)
    app.state.rules = build_rules_runtime()
    app.state.workflows = build_workflows_runtime(resolved)
    app.state.loader = build_loader_runtime(resolved)
    app.state.scheduling = build_scheduling_runtime(resolved)
    app.state.inventory = build_inventory_runtime(resolved)
    app.state.patient_billing = build_billing_runtime(resolved)
    app.state.resupply = build_resupply_runtime(resolved)
    app.state.resupply_employee = build_resupply_employee_runtime(resolved)
    app.state.portal = build_portal_runtime(resolved)
    app.state.pro_portal = build_pro_runtime(resolved)
    app.state.chat = build_chat_runtime(resolved)
    app.state.mailboxes = build_staff_mailboxes(resolved)
    app.state.video = build_video_runtime(resolved)
    app.state.referral_portal = build_referral_runtime(resolved, app.state.intake.outside.files)
    app.state.compliance = build_compliance_runtime(resolved)
    app.state.crm = build_crm_runtime(resolved)
    app.state.copilot = build_copilot_runtime(resolved)
    app.state.ai_agents = build_agents_runtime(resolved)
    app.state.payables = build_payables_runtime(resolved)
    app.state.integrations = build_integrations_runtime(resolved)
    app.state.emr = build_emr_runtime(resolved, system=app.state.intake.outside.dme)
    app.state.integration_mailboxes = build_integration_mailboxes(resolved)
    app.state.messaging_library = build_library_runtime(resolved)
    configure_item_responders(intake=app.state.intake, integrations=app.state.integrations.service)
    app.state.reporting = build_reporting_runtime(resolved)
    app.state.knowledge = build_knowledge_runtime(resolved)
    app.state.importing = build_importing_runtime(resolved)
    if resolved.hydra_public_url:
        # Platform access tokens from the BFF (ADR-003).
        app.state.hydra_verifier = HydraTokenVerifier(
            issuer=resolved.hydra_public_url, audience=resolved.hydra_audience
        )
        app.state.token_resolver = SqlTokenPrincipalResolver(get_databases(resolved))
    # Innermost of the three: its log line has the request id, and a refusal gets CORS headers.
    app.add_middleware(HttpGuard, trusted_proxies=resolved.trusted_proxy_list)
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["x-request-id"],
    )
    install_error_handlers(app)
    app.include_router(health_router)

    @app.get("/health/ready", tags=["health"])
    async def ready() -> dict[str, str]:
        return await readiness(resolved)

    app.include_router(identity_router, prefix="/api/v1")
    app.include_router(mfa_router, prefix="/api/v1")
    app.include_router(passkey_router, prefix="/api/v1")
    app.include_router(sign_in_methods_router, prefix="/api/v1")
    app.include_router(preference_router, prefix="/api/v1")
    app.include_router(people_admin_router, prefix="/api/v1")
    app.include_router(tenant_router, prefix="/api/v1")
    app.include_router(tenant_setup_router, prefix="/api/v1")
    app.include_router(tenant_roles_router, prefix="/api/v1")
    app.include_router(staff_router, prefix="/api/v1")
    app.include_router(billing_staff_router, prefix="/api/v1")
    app.include_router(ai_usage_staff_router, prefix="/api/v1")
    app.include_router(ai_usage_router, prefix="/api/v1")
    app.include_router(jobs_staff_router, prefix="/api/v1")
    app.include_router(loader_staff_router, prefix="/api/v1")
    app.include_router(app_version_staff_router, prefix="/api/v1")
    app.include_router(app_version_public_router, prefix="/api/v1")
    app.include_router(organization_look_router, prefix="/api/v1")
    app.include_router(api_accounts_router, prefix="/api/v1")
    app.include_router(audit_trail_router, prefix="/api/v1")
    app.include_router(partner_token_router, prefix="/api/v1")
    app.include_router(partner_products_router, prefix="/api/v1")
    app.include_router(organization_link_public_router, prefix="/api/v1")
    app.include_router(billing_client_router, prefix="/api/v1")
    app.include_router(employees_router, prefix="/api/v1")
    app.include_router(outreach_router, prefix="/api/v1")
    app.include_router(outreach_campaign_router, prefix="/api/v1")
    app.include_router(outreach_import_router, prefix="/api/v1")
    app.include_router(outreach_mailbox_router, prefix="/api/v1")
    app.include_router(outreach_reply_router, prefix="/api/v1")
    app.include_router(outreach_conversation_router, prefix="/api/v1")
    app.include_router(outreach_brain_router, prefix="/api/v1")
    app.include_router(outreach_email_router, prefix="/api/v1")
    app.include_router(outreach_report_router, prefix="/api/v1")
    app.include_router(outreach_track_router, prefix="/api/v1")
    app.include_router(outreach_public_router, prefix="/api/v1")
    app.include_router(outreach_scale_router, prefix="/api/v1")
    app.include_router(outreach_scale_public_router, prefix="/api/v1")
    app.include_router(intake_process_router, prefix="/api/v1")
    app.include_router(intake_browser_router, prefix="/api/v1")
    app.include_router(intake_board_views_router, prefix="/api/v1")
    app.include_router(intake_match_router, prefix="/api/v1")
    app.include_router(intake_connections_router, prefix="/api/v1")
    app.include_router(intake_qualification_router, prefix="/api/v1")
    app.include_router(intake_checks_router, prefix="/api/v1")
    app.include_router(intake_quality_router, prefix="/api/v1")
    app.include_router(intake_queues_router, prefix="/api/v1")
    app.include_router(intake_ready_router, prefix="/api/v1")
    app.include_router(intake_accuracy_router, prefix="/api/v1")
    app.include_router(intake_configured_checks_router, prefix="/api/v1")
    app.include_router(intake_endpoint_router, prefix="/api/v1")
    app.include_router(intake_referral_router, prefix="/api/v1")
    app.include_router(intake_numbers_router, prefix="/api/v1")
    app.include_router(intake_calls_router, prefix="/api/v1")
    app.include_router(intake_documents_router, prefix="/api/v1")
    app.include_router(intake_router, prefix="/api/v1")
    app.include_router(intake_public_router, prefix="/api/v1")
    app.include_router(reference_icd_router, prefix="/api/v1")
    app.include_router(reference_code_router, prefix="/api/v1")
    app.include_router(reference_crosswalk_router, prefix="/api/v1")

    app.include_router(reference_router, prefix="/api/v1")
    app.include_router(reference_records_router, prefix="/api/v1")
    app.include_router(directory_router, prefix="/api/v1")
    app.include_router(coverage_router, prefix="/api/v1")
    app.include_router(coverage_plan_router, prefix="/api/v1")
    app.include_router(eligibility_payer_settings_router, prefix="/api/v1")

    app.include_router(coverage_records_router, prefix="/api/v1")
    app.include_router(eligibility_router, prefix="/api/v1")
    app.include_router(contacts_consent_router, prefix="/api/v1")
    app.include_router(contacts_retention_router, prefix="/api/v1")
    app.include_router(contacts_record_router, prefix="/api/v1")
    app.include_router(contacts_router, prefix="/api/v1")
    app.include_router(documents_router, prefix="/api/v1")
    app.include_router(paperwork_router, prefix="/api/v1")
    app.include_router(delivery_router, prefix="/api/v1")
    app.include_router(order_safety_router, prefix="/api/v1")
    app.include_router(order_entry_router, prefix="/api/v1")
    app.include_router(fulfilment_router, prefix="/api/v1")
    app.include_router(shipment_router, prefix="/api/v1")
    app.include_router(address_router, prefix="/api/v1")
    app.include_router(order_types_router, prefix="/api/v1")
    app.include_router(order_type_profiles_router, prefix="/api/v1")
    app.include_router(order_cmn_router, prefix="/api/v1")
    app.include_router(order_actions_router, prefix="/api/v1")
    app.include_router(order_desk_router, prefix="/api/v1")
    app.include_router(order_grid_router, prefix="/api/v1")
    app.include_router(edit_locks_router, prefix="/api/v1")
    app.include_router(orders_router, prefix="/api/v1")
    app.include_router(workqueue_router, prefix="/api/v1")
    app.include_router(workqueue_organize_router, prefix="/api/v1")
    app.include_router(messaging_library_router, prefix="/api/v1")
    app.include_router(integrations_mailbox_router, prefix="/api/v1")
    app.include_router(video_router, prefix="/api/v1")
    app.include_router(video_public_router, prefix="/api/v1")
    app.include_router(messaging_router, prefix="/api/v1")
    app.include_router(recipient_check_router, prefix="/api/v1")
    app.include_router(messaging_public_router, prefix="/api/v1")
    app.include_router(rules_router, prefix="/api/v1")
    app.include_router(rules_checks_router, prefix="/api/v1")
    app.include_router(rules_runs_router, prefix="/api/v1")
    app.include_router(workflows_router, prefix="/api/v1")
    app.include_router(workflow_runs_router, prefix="/api/v1")
    app.include_router(scheduling_router, prefix="/api/v1")
    app.include_router(scheduling_route_router, prefix="/api/v1")
    app.include_router(inventory_router, prefix="/api/v1")
    app.include_router(inventory_transfer_router, prefix="/api/v1")
    app.include_router(inventory_insight_router, prefix="/api/v1")
    app.include_router(billing_medicare_zip_router, prefix="/api/v1")
    app.include_router(billing_pricing_router, prefix="/api/v1")
    app.include_router(billing_depth_router, prefix="/api/v1")
    app.include_router(billing_revenue_router, prefix="/api/v1")
    app.include_router(billing_coding_router, prefix="/api/v1")

    app.include_router(billing_claims_router, prefix="/api/v1")
    app.include_router(billing_remittance_router, prefix="/api/v1")
    app.include_router(billing_payment_router, prefix="/api/v1")
    app.include_router(billing_public_router, prefix="/api/v1")
    app.include_router(billing_card_router, prefix="/api/v1")
    app.include_router(billing_edi_router, prefix="/api/v1")
    app.include_router(billing_extras_router, prefix="/api/v1")
    app.include_router(billing_work_router, prefix="/api/v1")
    app.include_router(billing_statement_router, prefix="/api/v1")
    app.include_router(billing_switch_router, prefix="/api/v1")
    app.include_router(resupply_router, prefix="/api/v1")
    app.include_router(resupply_employee_router, prefix="/api/v1")
    app.include_router(resupply_public_router, prefix="/api/v1")
    app.include_router(portal_router, prefix="/api/v1")
    app.include_router(portal_public_router, prefix="/api/v1")
    app.include_router(pro_portal_router, prefix="/api/v1")
    app.include_router(pro_public_router, prefix="/api/v1")
    app.include_router(chat_router, prefix="/api/v1")
    app.include_router(chat_extras_router, prefix="/api/v1")
    app.include_router(chat_guest_extras_router, prefix="/api/v1")
    app.include_router(chat_widget_router, prefix="/api/v1")
    app.include_router(bell_router, prefix="/api/v1")
    app.include_router(chat_guest_router, prefix="/api/v1")
    # The referral portal shares the patient portal's `/public/portal/` session handling.
    app.include_router(referral_portal_router, prefix="/api/v1")
    app.include_router(referral_portal_public_router, prefix="/api/v1")
    app.include_router(secure_link_router, prefix="/api/v1")
    app.include_router(compliance_router, prefix="/api/v1")
    app.include_router(crm_router, prefix="/api/v1")
    app.include_router(crm_opportunity_router, prefix="/api/v1")
    app.include_router(crm_detail_router, prefix="/api/v1")
    app.include_router(copilot_router, prefix="/api/v1")
    app.include_router(ai_agents_router, prefix="/api/v1")
    app.include_router(payables_router, prefix="/api/v1")
    app.include_router(payables_invoice_router, prefix="/api/v1")
    app.include_router(mailbox_router, prefix="/api/v1")
    app.include_router(integration_log_router, prefix="/api/v1")
    app.include_router(integration_log_staff_router, prefix="/api/v1")
    app.include_router(knowledge_router, prefix="/api/v1")
    app.include_router(knowledge_staff_router, prefix="/api/v1")
    app.include_router(importing_router, prefix="/api/v1")
    app.include_router(coverage_master_router, prefix="/api/v1")
    app.include_router(billing_governance_router, prefix="/api/v1")
    app.include_router(order_type_versions_router, prefix="/api/v1")
    app.include_router(messaging_template_versions_router, prefix="/api/v1")
    app.include_router(inventory_product_router, prefix="/api/v1")
    app.include_router(rules_lists_router, prefix="/api/v1")
    app.include_router(payables_purchase_router, prefix="/api/v1")
    app.include_router(payables_detail_router, prefix="/api/v1")
    app.include_router(integrations_emr_router, prefix="/api/v1")
    app.include_router(integrations_router, prefix="/api/v1")
    app.include_router(hl7_public_router, prefix="/api/v1")
    app.include_router(reporting_router, prefix="/api/v1")
    app.include_router(support_access_router, prefix="/api/v1")
    app.include_router(support_access_staff_router, prefix="/api/v1")
    app.include_router(concierge_router, prefix="/api/v1")
    return app
