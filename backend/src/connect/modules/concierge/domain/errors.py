"""Concierge failures the API explains to a visitor."""

from connect.platform.common.errors import ConnectError


class ConciergeInputError(ConnectError):
    code = "invalid_request"
    status_code = 400


class LeadDeliveryError(ConnectError):
    """The team could not be told. The visitor is given the contact fallback."""

    code = "delivery_unavailable"
    status_code = 503


class LeadStorageError(ConnectError):
    """The lead could not be saved. The team email may still reach them."""

    code = "lead_storage_unavailable"
    status_code = 503
