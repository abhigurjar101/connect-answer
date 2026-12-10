"""SAML single sign-on against a local fake identity provider built here: a throwaway key
and certificate are made for each test run. No real identity provider is ever contacted."""

import base64
import zlib
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from lxml import etree  # pyright: ignore[reportAttributeAccessIssue]
from signxml.signer import XMLSigner

# Loaded first: importing `platform.tenancy` before `platform.auth` trips an import cycle.
import connect.platform.auth  # noqa: F401  # pyright: ignore[reportUnusedImport]
from connect.modules.identity.application.single_sign_on import (
    Editor,
    SamlSignIn,
    SingleSignOnSetup,
)
from connect.modules.identity.domain.saml import SamlSettings, check_saml_settings
from connect.modules.identity.infrastructure.saml import (
    SignedSamlReader,
    authn_request_url,
    sp_addresses,
    sp_metadata,
)
from connect.modules.identity.tests.fakes import MemoryUsers, make_user
from connect.modules.identity.tests.test_mfa import MemoryEvents
from connect.modules.identity.tests.test_sign_in_methods import MemoryAudit
from connect.platform.common.errors import ValidationError

NOW = datetime.now(UTC).replace(microsecond=0)
IDP = "https://idp.example.test/entity"
SP, ACS, METADATA = sp_addresses("https://bff.example.test", "CA-TEST0001")
REQUEST = "_request-1"
TENANT = UUID("33333333-3333-4333-8333-333333333333")
EXC_C14N = "http://www.w3.org/2001/10/xml-exc-c14n#"


def _key_and_cert(name: str = "fake-idp") -> tuple[bytes, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(NOW - timedelta(days=1))
        .not_valid_after(NOW + timedelta(days=365))
        .sign(key, hashes.SHA256())
    )
    pem = cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return private, pem


KEY, CERT = _key_and_cert()
OTHER_KEY, OTHER_CERT = _key_and_cert("attacker")


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _assertion_xml(
    *,
    assertion_id: str = "_assertion-1",
    name_id: str = "pat@example.test",
    issuer: str = IDP,
    audience: str = SP,
    recipient: str = ACS,
    in_response_to: str = REQUEST,
    not_on_or_after: datetime | None = None,
    issued: datetime | None = None,
) -> str:
    # `issued`: when the fake IdP signs it; the module's NOW unless a test needs the real time.
    at = issued or NOW
    until = _iso(not_on_or_after or at + timedelta(minutes=5))
    return (
        '<saml:Assertion xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion"'
        f' ID="{assertion_id}" Version="2.0" IssueInstant="{_iso(at)}">'
        f"<saml:Issuer>{issuer}</saml:Issuer>"
        "<saml:Subject>"
        '<saml:NameID Format="urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress">'
        f"{name_id}</saml:NameID>"
        '<saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer">'
        f'<saml:SubjectConfirmationData NotOnOrAfter="{until}" Recipient="{recipient}"'
        f' InResponseTo="{in_response_to}"/>'
        "</saml:SubjectConfirmation></saml:Subject>"
        f'<saml:Conditions NotBefore="{_iso(at - timedelta(minutes=1))}" NotOnOrAfter="{until}">'
        f"<saml:AudienceRestriction><saml:Audience>{audience}</saml:Audience>"
        "</saml:AudienceRestriction></saml:Conditions>"
        "</saml:Assertion>"
    )


def _sign(xml: str, *, key: bytes = KEY, cert: str = CERT) -> etree._Element:
    element = etree.fromstring(xml.encode("utf-8"))
    return XMLSigner(c14n_algorithm=EXC_C14N).sign(
        element, key=key, cert=cert, reference_uri=element.get("ID")
    )


def _response(assertion: etree._Element | None, *, status: str = "Success") -> str:
    root = etree.fromstring(
        (
            '<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol"'
            ' xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion"'
            f' ID="_response-1" Version="2.0" IssueInstant="{_iso(NOW)}" Destination="{ACS}"'
            f' InResponseTo="{REQUEST}"><saml:Issuer>{IDP}</saml:Issuer>'
            "<samlp:Status><samlp:StatusCode"
            f' Value="urn:oasis:names:tc:SAML:2.0:status:{status}"/></samlp:Status>'
            "</samlp:Response>"
        ).encode()
    )
    if assertion is not None:
        root.append(assertion)
    return base64.b64encode(etree.tostring(root)).decode("ascii")


class MemorySaml:
    def __init__(self, settings: SamlSettings) -> None:
        self.value = settings

    async def get(self) -> SamlSettings:
        return self.value

    async def save(
        self, tenant_id: UUID, settings: SamlSettings, *, by: UUID, now: datetime
    ) -> None:
        del tenant_id, by, now
        self.value = settings


class MemoryLedger:
    def __init__(self) -> None:
        self.seen: set[str] = set()

    async def remember(self, assertion_id: str, *, now: datetime, until: datetime) -> bool:
        del now, until
        if assertion_id in self.seen:
            return False
        self.seen.add(assertion_id)
        return True


READY = SamlSettings(
    enabled=True,
    idp_entity_id=IDP,
    idp_sso_url="https://idp.example.test/sso",
    idp_certificate=CERT,
)


def _sign_in(
    users: MemoryUsers | None = None, settings: SamlSettings = READY
) -> tuple[SamlSignIn, MemoryUsers, MemoryEvents, MemoryAudit]:
    users = users or MemoryUsers()
    events = MemoryEvents()
    audit = MemoryAudit()
    service = SamlSignIn(
        settings=MemorySaml(settings),
        reader=SignedSamlReader(),
        ledger=MemoryLedger(),
        users=users,
        events=events,
        audit=audit,
        clock=lambda: NOW,
    )
    return service, users, events, audit


async def _run(service: SamlSignIn, response: str) -> str:
    result = await service.execute(
        response, sp_entity_id=SP, acs_url=ACS, request_id=REQUEST, client_key="198.51.100.7"
    )
    return result.outcome if result.outcome != "rejected" else f"rejected:{result.reason}"


async def test_a_signed_assertion_for_an_existing_member_signs_in_once() -> None:
    users = MemoryUsers()
    person = make_user("pat@example.test")
    await users.add(person)
    service, _users, _events, audit = _sign_in(users)
    response = _response(_sign(_assertion_xml(name_id="Pat@Example.test")))
    result = await service.execute(
        response, sp_entity_id=SP, acs_url=ACS, request_id=REQUEST, client_key="198.51.100.7"
    )
    assert result.outcome == "passed" and result.user == person
    assert audit.actions() == ["single_sign_on.signed_in"]
    # The same assertion again is a replay.
    assert await _run(service, response) == "rejected:replay"


async def test_nobody_is_created_for_an_unknown_email() -> None:
    service, users, _events, _audit = _sign_in()
    assert await _run(service, _response(_sign(_assertion_xml()))) == "no_account"
    assert users.rows == {}


async def test_disabled_accounts_cannot_use_single_sign_on() -> None:
    users = MemoryUsers()
    await users.add(make_user("pat@example.test", status="disabled"))
    service, _users, _events, _audit = _sign_in(users)
    assert await _run(service, _response(_sign(_assertion_xml()))) == "no_account"


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"issuer": "https://evil.example.test"}, "issuer"),
        ({"audience": "https://someone-else.example.test"}, "audience"),
        ({"recipient": "https://bff.example.test/other"}, "recipient"),
        ({"in_response_to": "_other-request"}, "in_response_to"),
        ({"not_on_or_after": NOW - timedelta(minutes=5)}, "expired"),
    ],
)
async def test_every_check_is_enforced(change: dict[str, object], reason: str) -> None:
    users = MemoryUsers()
    await users.add(make_user("pat@example.test"))
    service, _users, _events, _audit = _sign_in(users)
    xml = _assertion_xml(**change)  # type: ignore[arg-type]
    assert await _run(service, _response(_sign(xml))) == f"rejected:{reason}"


async def test_signature_problems_are_refused() -> None:
    users = MemoryUsers()
    await users.add(make_user("pat@example.test"))
    await users.add(make_user("boss@example.test"))
    service, _users, _events, _audit = _sign_in(users)
    # Unsigned.
    unsigned = etree.fromstring(_assertion_xml().encode("utf-8"))
    assert await _run(service, _response(unsigned)) == "rejected:signature"
    # Signed by someone else, who puts their own certificate in the signature.
    forged = _sign(_assertion_xml(), key=OTHER_KEY, cert=OTHER_CERT)
    assert await _run(service, _response(forged)) == "rejected:signature"
    # Changed after signing.
    signed = _sign(_assertion_xml(assertion_id="_tampered"))
    name_id = signed.find(".//{urn:oasis:names:tc:SAML:2.0:assertion}NameID")
    assert name_id is not None
    name_id.text = "boss@example.test"
    assert await _run(service, _response(signed)) == "rejected:signature"
    # The identity provider said no.
    assert await _run(service, _response(None, status="Requester")) == "rejected:idp_status"
    # Not base64 or not XML.
    assert await _run(service, "!!!") in ("rejected:not_xml", "rejected:not_base64")


async def test_a_second_unsigned_assertion_cannot_ride_along() -> None:
    """Signature wrapping: a genuine signed assertion plus a forged one."""
    users = MemoryUsers()
    await users.add(make_user("pat@example.test"))
    await users.add(make_user("boss@example.test"))
    service, _users, _events, _audit = _sign_in(users)
    genuine = _sign(_assertion_xml(assertion_id="_genuine"))
    root = etree.fromstring(base64.b64decode(_response(genuine)))
    root.append(
        etree.fromstring(
            _assertion_xml(assertion_id="_evil", name_id="boss@example.test").encode("utf-8")
        )
    )
    wrapped = base64.b64encode(etree.tostring(root)).decode("ascii")
    assert await _run(service, wrapped) == "rejected:assertion_count"
    # The genuine assertion moved inside another element is refused too.
    root = etree.fromstring(base64.b64decode(_response(None)))
    holder = etree.SubElement(root, "{urn:oasis:names:tc:SAML:2.0:protocol}Extensions")
    holder.append(deepcopy(genuine))
    moved = base64.b64encode(etree.tostring(root)).decode("ascii")
    assert await _run(service, moved) == "rejected:assertion_count"


async def test_a_comment_inside_the_name_id_does_not_cut_it_short() -> None:
    users = MemoryUsers()
    await users.add(make_user("pat@example.test"))
    service, _users, _events, _audit = _sign_in(users)
    xml = _assertion_xml(name_id="pat@example.test<!---->.evil.test")
    assert await _run(service, _response(_sign(xml))) == "no_account"


async def test_a_document_type_is_refused() -> None:
    service, _users, _events, _audit = _sign_in()
    raw = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e "boom">]><x>&e;</x>'
    assert await _run(service, base64.b64encode(raw).decode()) == "rejected:doctype"


async def test_not_set_up_refuses_everything() -> None:
    service, _users, _events, _audit = _sign_in(settings=SamlSettings())
    assert await _run(service, _response(_sign(_assertion_xml()))) == "rejected:not_set_up"


def test_the_request_and_metadata() -> None:
    url = authn_request_url(
        idp_sso_url="https://idp.example.test/sso?tenant=1",
        sp_entity_id=SP,
        acs_url=ACS,
        request_id=REQUEST,
        relay_state="relay",
        now=NOW,
    )
    query = parse_qs(urlsplit(url).query)
    assert query["tenant"] == ["1"] and query["RelayState"] == ["relay"]
    xml = zlib.decompress(base64.b64decode(query["SAMLRequest"][0]), -15).decode()
    request = etree.fromstring(xml.encode())
    assert request.get("ID") == REQUEST
    assert request.get("AssertionConsumerServiceURL") == ACS
    metadata = etree.fromstring(sp_metadata(sp_entity_id=SP, acs_url=ACS).encode())
    assert metadata.get("entityID") == SP
    assert (
        SP.endswith("/bff/saml/CA-TEST0001") and f"{SP}/acs" == ACS and f"{SP}/metadata" == METADATA
    )


def test_settings_rules() -> None:
    with pytest.raises(ValidationError):
        check_saml_settings(
            enabled=True, idp_entity_id="", idp_sso_url="", idp_certificate="", require_saml=False
        )
    with pytest.raises(ValidationError):
        check_saml_settings(
            enabled=False, idp_entity_id="", idp_sso_url="", idp_certificate="", require_saml=True
        )
    with pytest.raises(ValidationError):
        check_saml_settings(
            enabled=False,
            idp_entity_id="x",
            idp_sso_url="http://idp.example.test",
            idp_certificate="",
            require_saml=False,
        )
    assert not SamlSettings().require_saml  # off by default


async def test_setup_checks_the_certificate_and_audits_labels_only() -> None:
    store = MemorySaml(SamlSettings())
    audit = MemoryAudit()
    setup = SingleSignOnSetup(store=store, reader=SignedSamlReader(), audit=audit)
    editor = Editor(user_id=UUID("44444444-4444-4444-8444-444444444444"), kind="user")
    with pytest.raises(ValidationError):
        await setup.save(
            editor,
            TENANT,
            enabled=True,
            idp_entity_id=IDP,
            idp_sso_url="https://idp.example.test/sso",
            idp_certificate="not a certificate",
            require_saml=False,
        )
    # The bare base64 body most identity providers show is accepted too.
    bare = "".join(line for line in CERT.splitlines() if "CERTIFICATE" not in line)
    saved = await setup.save(
        editor,
        TENANT,
        enabled=True,
        idp_entity_id=IDP,
        idp_sso_url="https://idp.example.test/sso",
        idp_certificate=bare,
        require_saml=True,
    )
    assert saved.ready and saved.require_saml
    info = setup.certificate(saved.idp_certificate)
    assert info is not None and "fake-idp" in info.subject
    entry = audit.rows[-1]
    assert entry.action == "single_sign_on.change"
    assert "BEGIN" not in str(entry.detail) and bare[:20] not in str(entry.detail)
    # A bare certificate verifies assertions too.
    users = MemoryUsers()
    await users.add(make_user("pat@example.test"))
    service, _users, _events, _audit = _sign_in(users, settings=store.value)
    assert await _run(service, _response(_sign(_assertion_xml(assertion_id="_bare")))) == "passed"
