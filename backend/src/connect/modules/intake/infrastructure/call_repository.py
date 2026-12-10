"""Intake's Voice AI calls and call settings on the tenant's database (t_0052).

The number dialled, the transcript, the recording reference, the checked values with their
quotes, a person's corrections and the times offered are sealed together with the
organization's data key, like every other patient value Intake keeps.
"""

from __future__ import annotations

import builtins
import json
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.intake.domain.calls import (
    CALL_PURPOSES,
    CALL_REVIEWS,
    CALL_STATES,
    CallPurpose,
    CallResult,
    CallReview,
    CallSettings,
    CallState,
    Checked,
    SlotOption,
    Turn,
    VoiceCall,
    settings_data,
    settings_from,
)
from connect.modules.intake.infrastructure.models import IntakeCallRow, IntakeCallSettingsRow
from connect.platform.common.time import utcnow
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place


def _purpose(value: str) -> CallPurpose:
    for purpose in CALL_PURPOSES:
        if purpose == value:
            return purpose
    return "payer_auth_status"


def _state(value: str) -> CallState:
    for state in CALL_STATES:
        if state == value:
            return state
    return "failed"


def _review(value: str) -> CallReview:
    for review in CALL_REVIEWS:
        if review == value:
            return review
    return "none"


def _sealed_part(call: VoiceCall) -> dict[str, Any]:
    return {
        "to": call.to_number,
        "turns": [[turn.speaker, turn.text] for turn in call.turns],
        "recording": call.recording,
        "values": [
            {
                "name": c.name,
                "label": c.label,
                "value": c.value,
                "quote": c.quote,
                "proven": c.proven,
                "why": c.why,
            }
            for c in call.result.values
        ],
        "problems": list(call.result.problems),
        "corrected": dict(call.corrected),
        "options": [
            [o.starts_at.isoformat(), o.ends_at.isoformat(), o.words] for o in call.options
        ],
    }


def _str(value: object) -> str:
    return value if isinstance(value, str) else ""


def _from_sealed(data: dict[str, Any]) -> dict[str, Any]:
    turns: list[Turn] = []
    for entry in cast(list[Any], data.get("turns") or []):
        if isinstance(entry, list) and len(cast(list[Any], entry)) == 2:
            speaker, said = cast(list[Any], entry)
            turns.append(Turn("assistant" if speaker == "assistant" else "callee", _str(said)))
    values: list[Checked] = []
    for entry in cast(list[Any], data.get("values") or []):
        if isinstance(entry, dict):
            item = cast(dict[str, Any], entry)
            values.append(
                Checked(
                    _str(item.get("name")),
                    _str(item.get("label")),
                    _str(item.get("value")),
                    _str(item.get("quote")),
                    item.get("proven") is True,
                    _str(item.get("why")),
                )
            )
    options: list[SlotOption] = []
    for entry in cast(list[Any], data.get("options") or []):
        if isinstance(entry, list) and len(cast(list[Any], entry)) == 3:
            starts, ends, said = cast(list[Any], entry)
            options.append(
                SlotOption(
                    datetime.fromisoformat(_str(starts)),
                    datetime.fromisoformat(_str(ends)),
                    _str(said),
                )
            )
    corrected = cast(dict[str, Any], data.get("corrected") or {})
    return {
        "to_number": _str(data.get("to")),
        "turns": tuple(turns),
        "recording": _str(data.get("recording")),
        "result": CallResult(
            tuple(values),
            tuple(_str(p) for p in cast(list[Any], data.get("problems") or [])),
        ),
        "corrected": {str(k): _str(v) for k, v in corrected.items()},
        "options": tuple(options),
    }


class SqlCalls:
    """Implements `CallStore`."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _seal(self, call: VoiceCall) -> bytes:
        cipher = await field_cipher(self._session)
        return cipher.seal(json.dumps(_sealed_part(call)), place("intake_calls", "sealed", call.id))

    async def add(self, call: VoiceCall) -> None:
        self._session.add(IntakeCallRow(id=call.id, **(await self._columns(call))))
        await self._session.flush()

    async def save(self, call: VoiceCall) -> None:
        row = await self._session.get(IntakeCallRow, call.id)
        if row is None or row.tenant_id != call.tenant_id:
            await self.add(call)
            return
        for key, value in (await self._columns(call)).items():
            setattr(row, key, value)
        await self._session.flush()

    async def _columns(self, call: VoiceCall) -> dict[str, Any]:
        return {
            "tenant_id": call.tenant_id,
            "case_id": call.case_id,
            "purpose": call.purpose,
            "state": call.state,
            "review": call.review,
            "attempt": call.attempt,
            "to_label": call.to_label,
            "number_key": call.number_key,
            "script_version": call.script_version,
            "provider_call_id": call.provider_call_id,
            "outcome": call.outcome,
            "due_at": call.due_at,
            "placed_at": call.placed_at,
            "ended_at": call.ended_at,
            "requested_by": call.requested_by,
            "decided_by": call.decided_by,
            "sealed": await self._seal(call),
            "created_at": call.created_at,
            "updated_at": call.updated_at,
        }

    async def _call(self, row: IntakeCallRow) -> VoiceCall:
        sealed: dict[str, Any] = {}
        if row.sealed is not None:
            cipher = await field_cipher(self._session)
            sealed = _from_sealed(
                cast(
                    dict[str, Any],
                    json.loads(
                        cipher.open(bytes(row.sealed), place("intake_calls", "sealed", row.id))
                    ),
                )
            )
        return VoiceCall(
            id=row.id,
            tenant_id=row.tenant_id,
            case_id=row.case_id,
            purpose=_purpose(row.purpose),
            state=_state(row.state),
            attempt=row.attempt,
            to_label=row.to_label,
            number_key=row.number_key,
            script_version=row.script_version,
            created_at=row.created_at,
            updated_at=row.updated_at,
            review=_review(row.review),
            due_at=row.due_at,
            placed_at=row.placed_at,
            ended_at=row.ended_at,
            provider_call_id=row.provider_call_id,
            requested_by=row.requested_by,
            decided_by=row.decided_by,
            outcome=row.outcome,
            **sealed,
        )

    async def get(self, tenant_id: UUID, call_id: UUID) -> VoiceCall | None:
        row = await self._session.get(IntakeCallRow, call_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return await self._call(row)

    async def for_case(self, tenant_id: UUID, case_id: UUID) -> builtins.list[VoiceCall]:
        rows = await self._session.scalars(
            select(IntakeCallRow)
            .where(IntakeCallRow.tenant_id == tenant_id, IntakeCallRow.case_id == case_id)
            .order_by(IntakeCallRow.created_at.desc())
        )
        return [await self._call(row) for row in rows]

    async def active(self, tenant_id: UUID) -> builtins.list[VoiceCall]:
        rows = await self._session.scalars(
            select(IntakeCallRow)
            .where(
                IntakeCallRow.tenant_id == tenant_id,
                IntakeCallRow.state.in_(("queued", "placed")),
            )
            .order_by(IntakeCallRow.created_at)
        )
        return [await self._call(row) for row in rows]

    async def placed_since(
        self, tenant_id: UUID, purpose: CallPurpose, key: str, since: datetime
    ) -> int:
        found = await self._session.scalar(
            select(func.count())
            .select_from(IntakeCallRow)
            .where(
                IntakeCallRow.tenant_id == tenant_id,
                IntakeCallRow.purpose == purpose,
                IntakeCallRow.number_key == key,
                IntakeCallRow.placed_at >= since,
            )
        )
        return int(found or 0)

    async def settings(self, tenant_id: UUID) -> CallSettings:
        row = await self._session.get(IntakeCallSettingsRow, tenant_id)
        return settings_from(row.data) if row is not None else CallSettings()

    async def save_settings(self, tenant_id: UUID, settings: CallSettings, by: UUID) -> None:
        row = await self._session.get(IntakeCallSettingsRow, tenant_id)
        data = settings_data(settings)
        if row is None:
            self._session.add(
                IntakeCallSettingsRow(
                    tenant_id=tenant_id, data=data, updated_by=by, updated_at=utcnow()
                )
            )
        else:
            row.data = data
            row.updated_by = by
            row.updated_at = utcnow()
        await self._session.flush()
