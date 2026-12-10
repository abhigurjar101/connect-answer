"""A translation service for tests only. Never reaches anything: it "translates" by marking
each text with the language, so a test can tell what was sent and what came back. The app
never uses it."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from connect.integrations.ports import NoAnswer, NotConnected


@dataclass
class FakeTextTranslator:
    configured: bool = True
    fails: bool = False
    asked: list[tuple[tuple[str, ...], str, str | None]] = field(default_factory=list)

    def translate(
        self, *, texts: Sequence[str], to: str, source: str | None = None
    ) -> Sequence[str]:
        if not self.configured:
            raise NotConnected("not set up")
        self.asked.append((tuple(texts), to, source))
        if self.fails:
            raise NoAnswer("no answer")
        return [f"[{to}] {text}" for text in texts]
