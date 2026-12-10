"""SAML 2.0 on the wire: the request we send, our metadata, and reading a response.

- The request goes by the HTTP-Redirect binding (deflated, base64, in the query string),
  unsigned, with a fresh id the response must answer (`InResponseTo`).
- The response comes back by HTTP-POST. Its assertion must be signed with the certificate
  the administrator saved; the signature is checked with signxml, and everything the
  sign-in uses is read from the signed element that signxml returns, never from the rest of
  the document. That is what stops signature-wrapping tricks.
- The XML parser resolves no entities, reads no DTD and fetches nothing. Comments are
  removed before anything is read, so a comment inside the NameID cannot cut it short.
- Encrypted assertions are not supported: the identity provider sends a signed, plain
  assertion over HTTPS.
"""

from __future__ import annotations

import base64
import binascii
import secrets
import zlib
from copy import deepcopy
from datetime import UTC, datetime
from urllib.parse import urlencode
from xml.sax.saxutils import escape, quoteattr

from cryptography import x509
from lxml import etree  # pyright: ignore[reportAttributeAccessIssue]
from signxml.algorithms import DigestAlgorithm, SignatureMethod
from signxml.exceptions import InvalidCertificate, InvalidInput, InvalidSignature
from signxml.verifier import SignatureConfiguration, XMLVerifier

from connect.modules.identity.application.single_sign_on import CertificateInfo, SamlRejected
from connect.modules.identity.domain.saml import SamlAssertion
from connect.platform.common.errors import ValidationError

PROTOCOL = "urn:oasis:names:tc:SAML:2.0:protocol"
ASSERTION = "urn:oasis:names:tc:SAML:2.0:assertion"
NS = {"samlp": PROTOCOL, "saml": ASSERTION}
SUCCESS = "urn:oasis:names:tc:SAML:2.0:status:Success"
BEARER = "urn:oasis:names:tc:SAML:2.0:cm:bearer"
EMAIL_FORMAT = "urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress"
MAX_RESPONSE_BYTES = 200_000

_SIGNATURE_METHODS = frozenset(
    {
        SignatureMethod.RSA_SHA256,
        SignatureMethod.RSA_SHA384,
        SignatureMethod.RSA_SHA512,
        SignatureMethod.ECDSA_SHA256,
        SignatureMethod.ECDSA_SHA384,
        SignatureMethod.ECDSA_SHA512,
    }
)
_DIGESTS = frozenset(
    {
        DigestAlgorithm.SHA256,
        DigestAlgorithm.SHA384,
        DigestAlgorithm.SHA512,
    }
)


def _parser() -> etree.XMLParser:
    return etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        remove_comments=True,
        remove_pis=True,
        huge_tree=False,
    )


def new_request_id() -> str:
    # An XML id must not start with a digit.
    return "_" + secrets.token_hex(20)


def _instant(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def authn_request_url(
    *,
    idp_sso_url: str,
    sp_entity_id: str,
    acs_url: str,
    request_id: str,
    relay_state: str,
    now: datetime,
) -> str:
    """The address the browser goes to: the identity provider, with our request."""
    xml = (
        f'<samlp:AuthnRequest xmlns:samlp="{PROTOCOL}" xmlns:saml="{ASSERTION}"'
        f' ID={quoteattr(request_id)} Version="2.0" IssueInstant={quoteattr(_instant(now))}'
        f" Destination={quoteattr(idp_sso_url)}"
        f" AssertionConsumerServiceURL={quoteattr(acs_url)}"
        ' ProtocolBinding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST">'
        f"<saml:Issuer>{escape(sp_entity_id)}</saml:Issuer>"
        f'<samlp:NameIDPolicy Format="{EMAIL_FORMAT}" AllowCreate="false"/>'
        "</samlp:AuthnRequest>"
    )
    compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
    deflated = compressor.compress(xml.encode("utf-8")) + compressor.flush()
    query = urlencode(
        {"SAMLRequest": base64.b64encode(deflated).decode("ascii"), "RelayState": relay_state}
    )
    joiner = "&" if "?" in idp_sso_url else "?"
    return f"{idp_sso_url}{joiner}{query}"


def sp_metadata(*, sp_entity_id: str, acs_url: str) -> str:
    """Our metadata, for the administrator to give their identity provider."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<md:EntityDescriptor xmlns:md="urn:oasis:names:tc:SAML:2.0:metadata"'
        f" entityID={quoteattr(sp_entity_id)}>"
        '<md:SPSSODescriptor AuthnRequestsSigned="false" WantAssertionsSigned="true"'
        f' protocolSupportEnumeration="{PROTOCOL}">'
        f"<md:NameIDFormat>{EMAIL_FORMAT}</md:NameIDFormat>"
        '<md:AssertionConsumerService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"'
        f' Location={quoteattr(acs_url)} index="0" isDefault="true"/>'
        "</md:SPSSODescriptor></md:EntityDescriptor>"
    )


def sp_addresses(bff_public_url: str, organization_code: str) -> tuple[str, str, str]:
    """Our entity id, assertion consumer address and metadata address for one organization."""
    base = f"{bff_public_url.rstrip('/')}/bff/saml/{organization_code.upper()}"
    return base, f"{base}/acs", f"{base}/metadata"


def _when(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise SamlRejected("bad_time") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _text(element: etree._Element | None) -> str:
    return "".join(element.itertext()).strip() if element is not None else ""


def normalize_certificate(pem: str) -> str:
    """Accept a PEM block or the bare base64 most identity providers show."""
    cleaned = pem.strip()
    if "BEGIN CERTIFICATE" in cleaned:
        return cleaned
    body = "".join(cleaned.split())
    lines = [body[index : index + 64] for index in range(0, len(body), 64)]
    return "-----BEGIN CERTIFICATE-----\n" + "\n".join(lines) + "\n-----END CERTIFICATE-----"


class SignedSamlReader:
    def certificate(self, pem: str) -> CertificateInfo:
        try:
            found = x509.load_pem_x509_certificate(normalize_certificate(pem).encode("ascii"))
        except (ValueError, UnicodeEncodeError) as exc:
            raise ValidationError(
                "that is not a certificate. Paste the identity provider's signing certificate"
                " (it starts with -----BEGIN CERTIFICATE-----)"
            ) from exc
        return CertificateInfo(
            subject=found.subject.rfc4514_string()[:200], not_after=found.not_valid_after_utc
        )

    def read(self, encoded_response: str, *, certificate: str) -> SamlAssertion:
        if len(encoded_response) > MAX_RESPONSE_BYTES:
            raise SamlRejected("too_large")
        try:
            raw = base64.b64decode(encoded_response, validate=False)
        except (binascii.Error, ValueError) as exc:
            raise SamlRejected("not_base64") from exc
        if b"<!DOCTYPE" in raw.upper():
            raise SamlRejected("doctype")
        try:
            root = etree.fromstring(raw, parser=_parser())
        except etree.XMLSyntaxError as exc:
            raise SamlRejected("not_xml") from exc
        if root.tag != f"{{{PROTOCOL}}}Response":
            raise SamlRejected("not_a_response")
        status = root.find("samlp:Status/samlp:StatusCode", NS)
        if status is None or status.get("Value") != SUCCESS:
            raise SamlRejected("idp_status")
        if root.findall(".//saml:EncryptedAssertion", NS):
            raise SamlRejected("encrypted_assertion")
        assertions = root.findall(".//saml:Assertion", NS)
        if len(assertions) != 1 or assertions[0].getparent() is not root:
            raise SamlRejected("assertion_count")
        standalone = etree.tostring(deepcopy(assertions[0]))
        try:
            verified = XMLVerifier().verify(
                standalone,
                x509_cert=normalize_certificate(certificate),
                parser=_parser(),
                expect_config=SignatureConfiguration(
                    signature_methods=_SIGNATURE_METHODS,
                    digest_algorithms=_DIGESTS,
                    ignore_ambiguous_key_info=True,
                ),
            )
        except (InvalidInput, InvalidSignature, InvalidCertificate) as exc:
            raise SamlRejected("signature") from exc
        except (ValueError, etree.XMLSyntaxError) as exc:
            raise SamlRejected("signature") from exc
        if isinstance(verified, list):
            raise SamlRejected("signature")
        signed = verified.signed_xml
        if signed is None or signed.tag != f"{{{ASSERTION}}}Assertion":
            raise SamlRejected("signature")
        return _assertion_of(signed)


def _assertion_of(signed: etree._Element) -> SamlAssertion:
    conditions = signed.find("saml:Conditions", NS)
    audiences = tuple(
        _text(item)
        for item in signed.findall("saml:Conditions/saml:AudienceRestriction/saml:Audience", NS)
    )
    recipient = in_response_to = ""
    confirmation_until: datetime | None = None
    for confirmation in signed.findall("saml:Subject/saml:SubjectConfirmation", NS):
        if confirmation.get("Method") != BEARER:
            continue
        data = confirmation.find("saml:SubjectConfirmationData", NS)
        if data is None:
            continue
        recipient = data.get("Recipient", "")
        in_response_to = data.get("InResponseTo", "")
        confirmation_until = _when(data.get("NotOnOrAfter"))
        break
    attributes: dict[str, tuple[str, ...]] = {}
    for attribute in signed.findall("saml:AttributeStatement/saml:Attribute", NS):
        name = attribute.get("Name", "")
        if name:
            attributes[name] = tuple(
                _text(value) for value in attribute.findall("saml:AttributeValue", NS)
            )
    return SamlAssertion(
        assertion_id=signed.get("ID", ""),
        issuer=_text(signed.find("saml:Issuer", NS)),
        issue_instant=_when(signed.get("IssueInstant")),
        name_id=_text(signed.find("saml:Subject/saml:NameID", NS)),
        audiences=audiences,
        not_before=_when(conditions.get("NotBefore")) if conditions is not None else None,
        not_on_or_after=_when(conditions.get("NotOnOrAfter")) if conditions is not None else None,
        recipient=recipient,
        in_response_to=in_response_to,
        confirmation_not_on_or_after=confirmation_until,
        attributes=attributes,
    )
