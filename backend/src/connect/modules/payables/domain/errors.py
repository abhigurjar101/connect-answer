"""Refusals by payables' own rules, told apart from a missing permission."""

from connect.platform.common.errors import ConflictError


class ApprovalRefused(ConflictError):
    """An approval the module's rules do not allow: the person who entered a bill above the
    settings' amount approving it, or an amount above the approver's role limit. The person
    may have every permission; the rule is about this bill or order. 409, code
    `approval_refused`, so a screen shows the reason instead of a missing permission."""

    code = "approval_refused"
