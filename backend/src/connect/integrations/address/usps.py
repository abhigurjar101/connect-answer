"""Address checks through the USPS Addresses API v3 (developers.usps.com). Needs the
owner's USPS developer app: its consumer key and secret (OAuth client credentials). No
payment account is needed.

    POST {base}/oauth2/v3/token                 client credentials (JSON)
    GET  {base}/addresses/v3/city-state?ZIPCode=
    GET  {base}/addresses/v3/address?streetAddress=&secondaryAddress=&city=&state=&ZIPCode=

The answer's `address` is how USPS writes it; `additionalInfo.DPVConfirmation` says whether
it is deliverable (Y), deliverable but its apartment or suite is missing (D) or not
confirmed (S), or not (N); `corrections` and `matches` carry USPS's own remarks. The record
is never changed here: the result suggests, and a person accepts. Addresses are never
logged.
"""

from __future__ import annotations

import re

import httpx

from connect.integrations.ports import (
    AddressCheckResult,
    AddressVerdict,
    CityState,
    NotConnected,
    PostalAddress,
)
from connect.integrations.shipping.http import as_list, body_of, dig
from connect.integrations.shipping.usps import TEST_BASE, usps_api

FIELDS = ("line1", "line2", "city", "state", "postal_code")
_DPV_NOTES = {
    "D": "the apartment or suite number is missing",
    "S": "the apartment or suite number could not be confirmed",
}


def _same(a: str, b: str) -> bool:
    return " ".join(a.upper().split()) == " ".join(b.upper().split())


class UspsAddressCheck:
    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        base_url: str = TEST_BASE,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._api = usps_api(client_id, client_secret, base_url, transport)

    @property
    def configured(self) -> bool:
        return self._api.configured

    def city_state(self, *, postal_code: str) -> CityState | None:
        if not self.configured:
            raise NotConnected("the USPS address check is not set up")
        zip5 = re.sub(r"\D", "", postal_code)[:5]
        answer = self._api.request(
            "GET", "/addresses/v3/city-state", what="find the ZIP code", params={"ZIPCode": zip5}
        )
        if answer.status_code in (400, 404):
            return None
        if answer.status_code != 200:
            raise self._api.refused(answer, "find the ZIP code")
        body = body_of(answer)
        city, state = str(body.get("city") or ""), str(body.get("state") or "")
        if not city or not state:
            return None
        return CityState(str(body.get("ZIPCode") or zip5), city, state)

    def check(self, address: PostalAddress) -> AddressCheckResult:
        if not self.configured:
            raise NotConnected("the USPS address check is not set up")
        params = {"streetAddress": address.line1, "state": address.state}
        if address.line2:
            params["secondaryAddress"] = address.line2
        if address.city:
            params["city"] = address.city
        digits = re.sub(r"\D", "", address.postal_code)
        zip5 = digits[:5]
        if zip5:
            params["ZIPCode"] = zip5
        if len(digits) == 9:
            params["ZIPPlus4"] = digits[5:]
        answer = self._api.request(
            "GET", "/addresses/v3/address", what="check the address", params=params
        )
        if answer.status_code in (400, 404):
            return AddressCheckResult("not_found", notes=("USPS could not find this address",))
        if answer.status_code != 200:
            raise self._api.refused(answer, "check the address")
        body = body_of(answer)
        dpv = str(dig(body, "additionalInfo", "DPVConfirmation") or "").upper()
        notes = [_DPV_NOTES[dpv]] if dpv in _DPV_NOTES else []
        if str(dig(body, "additionalInfo", "vacant") or "").upper() == "Y":
            notes.append("USPS lists this address as vacant")
        if str(dig(body, "additionalInfo", "business") or "").upper() == "Y":
            notes.append("this is a business address")
        remarks = as_list(body.get("corrections")) + as_list(body.get("matches"))
        codes = {str(dig(remark, "code") or "").strip() for remark in remarks}
        for remark in remarks:
            text = str(dig(remark, "text") or "").strip()
            if text and text not in notes:
                notes.append(text[:200])
        if dpv == "N":
            return AddressCheckResult(
                "not_found",
                notes=("USPS says this address is not deliverable", *notes),
                deliverable=False,
            )
        found = dig(body, "address")
        zip_code = str(dig(found, "ZIPCode") or zip5)
        plus4 = str(dig(found, "ZIPPlus4") or "")
        suggestion = PostalAddress(
            line1=str(dig(found, "streetAddress") or address.line1),
            line2=str(dig(found, "secondaryAddress") or ""),
            city=str(dig(found, "city") or address.city),
            state=str(dig(found, "state") or address.state),
            postal_code=f"{zip_code}-{plus4}" if plus4 else zip_code,
        )
        changed = tuple(
            field
            for field in FIELDS
            if not _same(str(getattr(address, field)), str(getattr(suggestion, field)))
            and not (
                field == "postal_code"
                and re.sub(r"\D", "", address.postal_code) == re.sub(r"\D", "", zip_code + plus4)
            )
        )
        # D: the building is known but its apartment or suite is missing; 22 several
        # addresses fit; 32 more information is needed.
        ambiguous = dpv == "D" or bool(codes & {"22", "32"})
        verdict: AddressVerdict = (
            "ambiguous" if ambiguous else "corrected" if changed else "confirmed"
        )
        return AddressCheckResult(
            verdict,
            suggestion=suggestion,
            changed=changed,
            notes=tuple(notes),
            deliverable=True if dpv == "Y" else False if dpv == "D" else None,
        )
