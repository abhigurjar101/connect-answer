"""A text to speech service for tests only. Never reaches anything: the "audio" is fixed
bytes that name the voice. The app never uses it."""

from __future__ import annotations

from dataclasses import dataclass, field

from connect.integrations.ports import NoAnswer, NotConnected


@dataclass
class FakeTextToSpeech:
    configured: bool = True
    fails: bool = False
    asked: list[tuple[str, str]] = field(default_factory=list)

    def speak(self, *, text: str, voice: str) -> bytes:
        if not self.configured:
            raise NotConnected("not set up")
        self.asked.append((text, voice))
        if self.fails:
            raise NoAnswer("no answer")
        return b"ID3-fake-" + voice.encode("ascii")
