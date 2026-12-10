"""The AI order summary: one question to the language model (our own Azure deployment,
through the AI usage meter), its answer plain text for a person to read. Nothing is kept
and nothing acts on it. Without a model it says the AI is not switched on."""

from __future__ import annotations

import asyncio

from connect.integrations.ports import (
    LanguageModel,
    LlmError,
    LlmMessage,
    LlmRateLimited,
    LlmTextDelta,
)
from connect.modules.orders.application.desk_ports import SummaryFacts
from connect.modules.orders.domain.orders import STATUS_LABEL
from connect.platform.common.errors import IntegrationNotConfigured, ServiceUnavailableError

NOT_ON = "The AI summary is not switched on for your organization."
MAX_SUMMARY = 2000

SYSTEM = (
    "You summarize one customer order of a business for the person who works it. Write at"
    " most six short sentences in plain English: what is ordered, where"
    " the order stands, what is still missing or blocking it, and what a person might do next."
    " Use only the facts given. Do not invent facts, give medical advice or decide anything."
)


def facts_text(facts: SummaryFacts) -> str:
    order = facts.order
    lines = [
        f"Order {order.number}, type {facts.type_label or 'not set'},"
        f" status {STATUS_LABEL[order.status]}.",
        f"For: {order.purpose}. Self pay: {'yes' if order.self_pay else 'no'}.",
        f"Order date: {order.order_date or 'not set'}."
        f" Needed by: {order.needed_date or 'not set'}.",
        "Items: " + (", ".join(f"{i.code} x{i.quantity}" for i in order.items) or "none") + ".",
    ]
    if order.approval:
        lines.append(f"Approval: {order.approval}.")
    if facts.history:
        lines.append(
            "Status moves: "
            + "; ".join(
                f"{m.at.date().isoformat()} to {STATUS_LABEL[m.to_status]}"
                + (f" ({m.reason})" if m.reason else "")
                for m in facts.history
            )
            + "."
        )
    lines.append("Checks not passing: " + ("; ".join(facts.failing_checks) or "none") + ".")
    if facts.open_notes:
        lines.append("Open notes: " + " | ".join(facts.open_notes) + ".")
    if facts.custom:
        lines.append("Other fields: " + "; ".join(f"{k}: {v}" for k, v in facts.custom) + ".")
    return "\n".join(lines)


class ModelOrderSummarizer:
    def __init__(self, model: LanguageModel | None) -> None:
        self._model = model

    @property
    def configured(self) -> bool:
        return self._model is not None

    def _ask(self, content: str) -> str:
        model = self._model
        if model is None:
            raise ServiceUnavailableError(NOT_ON)
        said = ""
        try:
            conversation = model.start(
                system=SYSTEM, tools=[], messages=[LlmMessage(role="user", content=content)]
            )
            for item in conversation.stream_turn():
                if isinstance(item, LlmTextDelta):
                    said += item.text
                elif item.stop_reason == "refusal":
                    raise ServiceUnavailableError("The AI could not summarize this order.")
        except IntegrationNotConfigured as error:
            raise ServiceUnavailableError(NOT_ON) from error
        except LlmRateLimited as error:
            raise ServiceUnavailableError(
                "The AI service is busy. Try again in a minute."
            ) from error
        except LlmError as error:
            raise ServiceUnavailableError(
                "The AI service did not answer. Try again in a minute."
            ) from error
        text = said.strip()
        if not text:
            raise ServiceUnavailableError("The AI gave no summary. Try again.")
        return text[:MAX_SUMMARY]

    async def summarize(self, facts: SummaryFacts) -> str:
        return await asyncio.to_thread(self._ask, facts_text(facts))
