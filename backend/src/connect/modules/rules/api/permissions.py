"""What each rule set route asks of the person (the tenant permission catalog, D35)."""

from typing import Any

from fastapi import Depends

from connect.platform.auth.permissions import EXTENSION, needs, require_permission
from connect.platform.security.catalog import RULES_APPROVE, RULES_CHANGE, RULES_SEE, Level

SEE = needs(RULES_SEE, Level.READ)
CHANGE = needs(RULES_CHANGE, Level.WRITE)
APPROVE = needs(RULES_APPROVE, Level.WRITE)
WRITE_AND_APPROVE: dict[str, Any] = {
    "dependencies": [
        Depends(require_permission(RULES_CHANGE, Level.WRITE)),
        Depends(require_permission(RULES_APPROVE, Level.WRITE)),
    ],
    "openapi_extra": {EXTENSION: {"code": RULES_APPROVE, "level": "write"}},
}
"""Writing a version and approving it in one step needs both: `rules.change` to write it and
`rules.approve` to approve it. The catalog names the approval, the rarer of the two."""
