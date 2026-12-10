"""What a client's people do with Intake's messages: change their wording, see every
message on an order, send a patient message now or later, and download the order status
form."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.engine import Engine
from connect.modules.intake.application.ports import Store
from connect.modules.intake.domain.messages import SentMessage
from connect.modules.intake.domain.templates import (
    BUILT_IN,
    CHANNELS,
    KIND_LABEL,
    MESSAGE_KINDS,
    Audience,
    MessageKind,
    Template,
    TemplateChannel,
    allowed_fields,
    audience,
    clean_template,
    message_kind,
    patient_kind,
    template_channel,
)
from connect.platform.common.errors import (
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.common.time import utcnow


@dataclass(frozen=True, slots=True)
class TemplateView:
    kind: MessageKind
    channel: TemplateChannel
    audience: Audience
    label: str
    built_in: str
    body: str
    """The client's wording. Empty for the built-in."""
    version: int
    updated_at: datetime | None
    fields: tuple[str, ...]


class MessageDesk:
    def __init__(
        self, store: Store, engine: Engine, *, now: Callable[[], datetime] = utcnow
    ) -> None:
        self._store = store
        self._engine = engine
        self._now = now

    async def templates(self, tenant_id: UUID) -> list[TemplateView]:
        saved = {(t.kind, t.channel): t for t in await self._store.templates(tenant_id)}
        views: list[TemplateView] = []
        for kind in MESSAGE_KINDS:
            for channel in CHANNELS[kind]:
                template = saved.get((kind, channel))
                views.append(
                    TemplateView(
                        kind=kind,
                        channel=channel,
                        audience=audience(kind),
                        label=KIND_LABEL[kind],
                        built_in=BUILT_IN[kind],
                        body=template.body if template else "",
                        version=template.version if template else 0,
                        updated_at=template.updated_at if template else None,
                        fields=allowed_fields(kind),
                    )
                )
        return views

    async def save_template(
        self, tenant_id: UUID, actor: Actor, kind: str, channel: str, body: str
    ) -> list[TemplateView]:
        """Save a client's wording. An empty body goes back to the built-in wording. Each
        save is a new version."""
        if not actor.administrator:
            raise PermissionDeniedError("only an owner or admin can change this")
        which = message_kind(kind)
        how = template_channel(which, channel)
        text = clean_template(which, how, body)
        if text and text == BUILT_IN[which]:
            text = ""
        before = await self._store.template(tenant_id, which, how)
        if before is not None and before.body == text:
            return await self.templates(tenant_id)
        if before is None and not text:
            return await self.templates(tenant_id)
        await self._store.save_template(
            Template(
                tenant_id=tenant_id,
                kind=which,
                channel=how,
                body=text,
                version=(before.version if before else 0) + 1,
                updated_at=self._now(),
                updated_by=actor.user_id,
            )
        )
        return await self.templates(tenant_id)

    async def timeline(self, tenant_id: UUID, case_id: UUID) -> list[SentMessage]:
        """Every message on the order, newest first."""
        if await self._store.get_case(tenant_id, case_id) is None:
            raise NotFoundError("case not found")
        return await self._store.messages(tenant_id, case_id)

    async def send(
        self,
        tenant_id: UUID,
        actor: Actor,
        case_id: UUID,
        *,
        kind: str,
        channel: str,
        when: datetime | None,
    ) -> list[SentMessage]:
        if channel not in ("text", "email"):
            raise ValidationError("choose text or email")
        await self._engine.send_later(
            tenant_id,
            case_id,
            patient_kind(kind),
            "email" if channel == "email" else "text",
            when,
            by=actor.user_id,
        )
        return await self._store.messages(tenant_id, case_id)

    async def new_link(self, tenant_id: UUID, actor: Actor, case_id: UUID) -> list[SentMessage]:
        """Send the patient a fresh link, when the old one expired or was lost."""
        await self._engine.send_new_link(tenant_id, case_id, by=actor.user_id)
        # A new link from staff lifts any lock from wrong dates of birth.
        await self._store.clear_link_tries(tenant_id, case_id)
        return await self._store.messages(tenant_id, case_id)

    async def cancel(
        self, tenant_id: UUID, actor: Actor, case_id: UUID, message_id: UUID
    ) -> list[SentMessage]:
        await self._engine.cancel_message(tenant_id, case_id, message_id, by=actor.user_id)
        return await self._store.messages(tenant_id, case_id)

    async def form(self, tenant_id: UUID, case_id: UUID) -> tuple[str, bytes]:
        return await self._engine.form_for(tenant_id, case_id)
