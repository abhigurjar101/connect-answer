"""A page sorter that asks the language model what each page is and whom it names.

Its answer is only a proposal. The engine checks it (every page once, a known kind, the
name and birth date on the page), cross-checks it with the keyword sorter, and sends
anything it is not sure of to a person.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, cast

from connect.integrations.ports import (
    DocumentReadError,
    DocumentText,
    LanguageModel,
    LlmError,
    LlmMessage,
    LlmTextDelta,
    SortedPage,
)
from connect.modules.intake.infrastructure.model_reader import json_object

_SYSTEM = """You sort the pages of faxes that arrive at a medical equipment supplier. Most are
orders; some are records requests, signed forms sent back, remittances (explanations of
benefits), letters from payers, or marketing.

You are given the text of each page and the kinds of document a page can be. For every
page say its kind, and the patient's name and birth date exactly as that page writes them.

Rules:
- Give every page once, by its page number. Use only the kinds listed.
- If you cannot tell what a page is, give the kind "other". Never guess a kind.
- Copy the name and the birth date character for character from that page. If the page
  does not write them, leave them empty. Never take them from another page.

Answer with one JSON object and nothing else, in this shape:
{"pages": [{"page": <number>, "kind": "<kind>", "name": "<name or empty>",
"birth_date": "<birth date or empty>"}]}"""


def _prompt(text: DocumentText, kinds: Sequence[str]) -> str:
    pages = "\n\n".join(
        f"--- page {page.number} ---\n" + "\n".join(line.text for line in page.lines)
        for page in text.pages
    )
    return f"Kinds: {', '.join(kinds)}\n\nDocument:\n{pages}"


def _pages(answer: Mapping[str, object]) -> list[SortedPage]:
    raw = answer.get("pages")
    if not isinstance(raw, list):
        raise DocumentReadError("The model did not return a list of pages.")
    found: list[SortedPage] = []
    for entry in cast(list[Any], raw):
        if not isinstance(entry, dict):
            continue
        item = cast(dict[str, Any], entry)
        page, kind = item.get("page"), item.get("kind")
        if not isinstance(page, int) or isinstance(page, bool) or not isinstance(kind, str):
            # Dropped, never repaired: the engine finds the page missing and asks a person.
            continue
        name, born = item.get("name", ""), item.get("birth_date", "")
        found.append(
            SortedPage(
                page,
                kind,
                sure=True,
                name=name if isinstance(name, str) else "",
                birth_date=born if isinstance(born, str) else "",
            )
        )
    return found


class ModelPageSorter:
    """Implements `PageSorter` with the model in our own Azure subscription."""

    method = "model_sort"

    def __init__(self, model: LanguageModel) -> None:
        self._model = model

    def sort(self, *, text: DocumentText, kinds: Sequence[str]) -> Sequence[SortedPage]:
        said: list[str] = []
        try:
            conversation = self._model.start(
                system=_SYSTEM, tools=[], messages=[LlmMessage("user", _prompt(text, kinds))]
            )
            for item in conversation.stream_turn():
                if isinstance(item, LlmTextDelta):
                    said.append(item.text)
                    continue
                if item.stop_reason != "end":
                    raise DocumentReadError("The model did not finish its answer.")
        except LlmError as error:
            raise DocumentReadError(f"The model could not sort the pages ({error}).") from error
        answer = json_object("".join(said))
        if answer is None:
            raise DocumentReadError("The model did not say what the pages are.")
        return _pages(answer)
