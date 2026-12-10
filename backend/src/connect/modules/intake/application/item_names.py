"""The name of each item on several orders at once (owner decision P30, 1 December 2026):
the client's catalogue item, else the words on the fax, else CMS's short description.

Used by the order status form and written order, the work list, the board and the
patient's estimate. Never by a patient message: those carry no item names (P19). One read
of the catalogue and one of the HCPCS codes serve every order asked about.
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from connect.modules.intake.application.ports import Catalogue, Store
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.catalogue import CatalogueItem, match_lines, picks_of
from connect.modules.intake.domain.order_lines import describe
from connect.modules.intake.domain.orders import Order

MAX_NAMED = 60
"""Characters of one name shown in a list."""


async def item_names(
    store: Store,
    catalogue: Catalogue | None,
    tenant_id: UUID,
    pairs: Sequence[tuple[Case, Order]],
) -> dict[UUID, dict[str, str]]:
    """By order id: each item's code and its name, or an empty name when nothing names it."""
    codes = list(dict.fromkeys(item.hcpcs for _case, order in pairs for item in order.items))
    if not codes:
        return {}
    cms = await store.hcpcs_codes(tenant_id, codes)
    items: Sequence[CatalogueItem] = ()
    if catalogue is not None:
        items = await catalogue.items_for(tenant_id, codes)
    found: dict[UUID, dict[str, str]] = {}
    for case, order in pairs:
        matched = match_lines(order.items, items, picks_of(case.marks))
        found[order.id] = {
            item.hcpcs: describe(item.hcpcs, match, case.values, cms.get(item.hcpcs))[0][:MAX_NAMED]
            for item, match in zip(order.items, matched, strict=True)
        }
    return found


def items_words(names: dict[str, str]) -> str:
    """ "Cont airway pressure device (E0601), Sample mask (A7030)": each item with its
    code; a code nothing names stands alone."""
    return ", ".join(f"{name} ({code})" if name else code for code, name in names.items())
