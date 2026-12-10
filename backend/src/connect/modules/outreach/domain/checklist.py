"""What is still missing before Sam can be started.

Each item is worked out from the data it covers, never from a flag someone ticks.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from connect.modules.outreach.domain.agent import Settings, legal_gaps

ItemState = Literal["done", "todo"]


@dataclass(frozen=True, slots=True)
class Item:
    key: str
    title: str
    detail: str
    state: ItemState


@dataclass(frozen=True, slots=True)
class Checklist:
    items: tuple[Item, ...]

    @property
    def done(self) -> int:
        return sum(1 for item in self.items if item.state == "done")

    @property
    def ready(self) -> bool:
        return all(item.state == "done" for item in self.items)


def build_checklist(
    *, settings: Settings, active_leads: int, template_saved: bool, mailbox_connected: bool
) -> Checklist:
    # The same details the law needs before Sam may write to real leads.
    business = not legal_gaps(settings)
    return Checklist(
        items=(
            Item(
                key="business",
                title="Tell Sam about your business",
                detail=(
                    "Your business name, mailing address and the name your emails come "
                    "from. The law says every email must show them."
                ),
                state="done" if business else "todo",
            ),
            Item(
                key="leads",
                title="Add your leads",
                detail="The people Sam will write to. Type them in or bring a file.",
                state="done" if active_leads > 0 else "todo",
            ),
            Item(
                key="email",
                title="Write the email",
                detail="One email Sam sends to each lead, with their name filled in.",
                state="done" if template_saved else "todo",
            ),
            Item(
                key="mailbox",
                title="Connect your mailbox",
                detail=(
                    "Sam sends from your own Microsoft 365, Outlook or Google mailbox, so "
                    "replies come back to you."
                ),
                state="done" if mailbox_connected else "todo",
            ),
        )
    )
