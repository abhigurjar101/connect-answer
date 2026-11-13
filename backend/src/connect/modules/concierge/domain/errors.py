"""Concierge failures the API explains to a visitor."""

from connect.platform.common.errors import ConnectError


class ConciergeInputError(ConnectError):
    code = "invalid_request"
    status_code = 400


class LeadDeliveryError(ConnectError):
    """The team could not be told. The visitor is given the contact fallback."""

    code = "delivery_unavailable"
    status_code = 503
