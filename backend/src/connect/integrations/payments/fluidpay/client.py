"""FluidPay adapter. Wired when the plans module starts."""

from connect.platform.common.errors import IntegrationNotConfigured


class FluidPayPayments:
    def charge(self, *, amount_cents: int, currency: str, reference: str) -> str:
        raise IntegrationNotConfigured("FluidPay is not enabled in this skeleton")
