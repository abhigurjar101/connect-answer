"""A stand-in exclusion list for tests and a developer's machine. Synthetic entries only."""

from __future__ import annotations

from dataclasses import dataclass, field

from connect.integrations.exclusions.oig_leie import ListIndex, search
from connect.integrations.ports import (
    ExclusionAnswer,
    ExclusionEntry,
    ExclusionQuery,
    OutsideSystemError,
)


@dataclass
class FakeExclusionList:
    """`ExclusionList` over the entries it is given. `down` makes every lookup fail, as
    an unreachable list would."""

    entries: list[ExclusionEntry] = field(default_factory=list[ExclusionEntry])
    down: bool = False
    list_date: str = "2026-12-01"
    asked: list[ExclusionQuery] = field(default_factory=list[ExclusionQuery])

    @property
    def source(self) -> str:
        return "oig_leie"

    def screen(self, query: ExclusionQuery) -> ExclusionAnswer:
        self.asked.append(query)
        if self.down:
            raise OutsideSystemError("The exclusion list could not be reached.")
        return ExclusionAnswer("oig_leie", search(ListIndex(self.entries), query), self.list_date)
