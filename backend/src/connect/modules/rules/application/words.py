"""A person's words to a draft custom check (master prompt v4, section 5).

The writer proposes a body made only of the building blocks and the fields a custom check
may read; the Check Studio then cleans it like any body a person built, and keeps it only
as a draft for the organization's approver. The model never sees patient data here: only
the person's sentence and the list of field names. It never writes code, and nothing it
answers is run: a body is data.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any, Protocol

from connect.integrations.ports import LanguageModel, LlmError, LlmMessage, LlmToolSpec, LlmTurnEnd
from connect.modules.rules.domain.custom import CUSTOM_CHECK_SCHEMA
from connect.platform.common.errors import ServiceUnavailableError


class CheckWriter(Protocol):
    @property
    def kind(self) -> str:
        """`model` or `local`."""
        ...

    async def write(self, words: str, fields: Mapping[str, tuple[str, str]]) -> Mapping[str, Any]:
        """A proposed custom check body (key, label, stage, severity and a block or
        blocks), not yet cleaned."""
        ...


TOOL = "draft_custom_check"
MAX_WORDS = 2000

SYSTEM = (
    "You turn a supplier's sentence into one custom check for durable medical equipment"
    " orders, for a person to review. Use only the building blocks and the field names"
    " listed; never invent a field. Give a short key in snake_case, a plain label, a stage"
    " from 1 to 7 (3 is verification and qualification), severity warning, and one block"
    " or up to eight blocks joined by all or any. If the sentence cannot be written with"
    " the blocks, answer with the closest field_present block and say so in the label."
    " Answer only by calling the tool."
)


def _fields_text(fields: Mapping[str, tuple[str, str]]) -> str:
    return "\n".join(f"- {name} ({kind}): {label}" for name, (kind, label) in fields.items())


class ModelCheckWriter:
    kind = "model"

    def __init__(self, model: LanguageModel) -> None:
        self._model = model

    def _write(self, words: str, fields: Mapping[str, tuple[str, str]]) -> Mapping[str, Any]:
        conversation = self._model.start(
            system=SYSTEM,
            tools=[LlmToolSpec(TOOL, "Draft one custom check from blocks.", CUSTOM_CHECK_SCHEMA)],
            messages=[
                LlmMessage(
                    "user",
                    f"Fields a check may read:\n{_fields_text(fields)}\n\nThe check, in the"
                    f" supplier's words:\n{words[:MAX_WORDS]}",
                )
            ],
        )
        for event in conversation.stream_turn():
            if isinstance(event, LlmTurnEnd):
                for call in event.tool_calls:
                    if call.name == TOOL:
                        return dict(call.arguments)
        return {}

    async def write(self, words: str, fields: Mapping[str, tuple[str, str]]) -> Mapping[str, Any]:
        try:
            return await asyncio.to_thread(self._write, words, fields)
        except LlmError as error:
            raise ServiceUnavailableError("the AI model did not answer; try again later") from error
