"""A local stand-in for a CAPTCHA vendor. No vendor, no network call, no key: the page
shows a box to tick, which gives the token `FAKE_PASS`; any other token fails, so a script
that skips the box is refused on a developer's machine too."""

from __future__ import annotations

NAME = "fake"
FAKE_PASS = "fake-captcha-passed"


class FakeCaptcha:
    def __init__(self) -> None:
        self.checked: list[str] = []

    @property
    def name(self) -> str:
        return NAME

    @property
    def site_key(self) -> str:
        return ""

    def verify(self, *, token: str, caller: str) -> bool:
        self.checked.append(token)
        return token == FAKE_PASS
