"""Reads a finished Voice AI call with the language model: what was said, as values with
the words that prove them.

Its answer is only a proposal. Code keeps a value only when its quote was said by the
person called and holds the value (`domain/calls.check_result`).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, cast

from connect.integrations.ports import (
    LanguageModel,
    LlmError,
    LlmMessage,
    LlmTextDelta,
    OutsideSystemError,
)
from connect.modules.intake.domain.calls import CallPurpose, FieldDef, Proposed, Turn
from connect.modules.intake.infrastructure.model_reader import json_object

_SYSTEM = """You read the transcript of a phone call made for a medical equipment supplier,
and say what the person called told us.

You are given the fields to find. For each field you find, give its value and a quote:
the exact words from ONE line spoken by the person called (marked CALLEE) that say it.
Copy the quote character for character. For the field "chosen_time" only, quote the
ASSISTANT line that read the chosen time back, and give the time exactly as it was read.

Rules:
- Never guess. If the person called did not clearly say it, leave the field out.
- For "outcome" give one of: approved, denied, pending, more_info, submitted.
- For "active" give yes or no.
- Amounts are numbers only, without $ or %.

Answer with one JSON object and nothing else, in this shape:
{"values": [{"name": "<field>", "value": "<value>", "quote": "<exact words>"}]}"""


def _prompt(lines: Sequence[Turn], fields: Sequence[FieldDef]) -> str:
    wanted = "\n".join(f"- {f.name}: {f.label}" for f in fields)
    said = "\n".join(
        f"{'CALLEE' if line.speaker == 'callee' else 'ASSISTANT'}: {line.text}" for line in lines
    )
    return f"Fields:\n{wanted}\n\nTranscript:\n{said}"


class ModelCallExtractor:
    """Implements `CallExtractor` with the model in our own Azure subscription."""

    def __init__(self, model: LanguageModel) -> None:
        self._model = model

    def extract(
        self, *, purpose: CallPurpose, lines: Sequence[Turn], fields: Sequence[FieldDef]
    ) -> list[Proposed]:
        del purpose  # the fields say what to look for
        said: list[str] = []
        try:
            conversation = self._model.start(
                system=_SYSTEM, tools=[], messages=[LlmMessage("user", _prompt(lines, fields))]
            )
            for item in conversation.stream_turn():
                if isinstance(item, LlmTextDelta):
                    said.append(item.text)
                    continue
                if item.stop_reason != "end":
                    raise OutsideSystemError("The model did not finish its answer.")
        except LlmError as error:
            raise OutsideSystemError("The model could not read the call.") from error
        answer = json_object("".join(said))
        if answer is None:
            raise OutsideSystemError("The model did not say what was said on the call.")
        raw = answer.get("values")
        if not isinstance(raw, list):
            return []
        found: list[Proposed] = []
        names = {f.name for f in fields}
        for entry in cast(list[Any], raw):
            if not isinstance(entry, dict):
                continue
            item = cast(dict[str, Any], entry)
            name, value, quote = item.get("name"), item.get("value"), item.get("quote")
            if (
                isinstance(name, str)
                and name in names
                and isinstance(value, str | int | float)
                and not isinstance(value, bool)
                and isinstance(quote, str)
            ):
                found.append(Proposed(name, str(value), quote))
        return found
