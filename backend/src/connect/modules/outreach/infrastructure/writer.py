"""Turns the language-model port into one plain question and answer for Sam's Brain.

No tools are offered, so a model that is shown hostile text from a website or a document
can only answer with text, which is then checked before anything is saved or shown.
"""

from __future__ import annotations

from connect.integrations.ports import (
    LanguageModel,
    LlmError,
    LlmMessage,
    LlmRateLimited,
    LlmTextDelta,
)
from connect.modules.outreach.application.ports import WriterError
from connect.platform.common.errors import IntegrationNotConfigured

_MAX_ANSWER = 12_000


class LlmWriter:
    def __init__(self, model: LanguageModel) -> None:
        self._model = model

    def complete(self, *, system: str, user: str) -> str:
        text = ""
        try:
            conversation = self._model.start(
                system=system, tools=[], messages=[LlmMessage(role="user", content=user)]
            )
            for item in conversation.stream_turn():
                if isinstance(item, LlmTextDelta):
                    text += item.text
                elif item.stop_reason in ("refusal", "truncated"):
                    raise WriterError("Sam could not answer that. Try rewording it.")
        except IntegrationNotConfigured as error:
            raise WriterError(
                "AI is not switched on for this server yet. Ask your administrator."
            ) from error
        except LlmRateLimited as error:
            raise WriterError("The AI service is busy. Try again in a minute.") from error
        except LlmError as error:
            raise WriterError("The AI service did not answer. Try again in a minute.") from error
        return text[:_MAX_ANSWER]
