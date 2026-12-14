"""Which module takes a text reply to the question it asked.

Messaging keeps, on each text it sends, what the text asks; a reply that answers it is
passed to the module that asked, by the module's name. Wired here, not in
`composition/messaging/wiring.py`, because the modules that ask (resupply) are themselves wired with
messaging: importing them there would go round in a circle.
"""

from __future__ import annotations

from collections.abc import Mapping

from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.resupply.wiring import ResupplyReplies
from connect.modules.messaging.application.ports import ReplyRouter
from connect.modules.messaging.application.service import MessagingService
from connect.modules.resupply.domain.programs import OWNER as RESUPPLY


def reply_routers(session: AsyncSession, messaging: MessagingService) -> Mapping[str, ReplyRouter]:
    """On a tenant's session: each module that takes replies, by its name."""
    return {
        RESUPPLY: ResupplyReplies(session, messaging),
    }
