"""Platform sign-in pieces (ADR-003): Hydra access and logout tokens, the BFF's return
address allowlist, its cookie name and PKCE."""

import base64
import hashlib
import time
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from connect.hosts.bff.app import cookie_name, safe_return_to
from connect.hosts.bff.hydra import pkce_pair
from connect.platform.auth.hydra import HydraTokenVerifier, claims_of
from connect.platform.common.errors import UnauthorizedError
from connect.platform.config.settings import Settings

ISSUER = "https://auth.example.test/"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
USER = uuid4()


class _Keys:
    """Stands in for the issuer's JWKS endpoint."""

    def __init__(self) -> None:
        self.calls = 0

    def get_signing_key_from_jwt(self, token: str) -> Any:
        self.calls += 1
        return jwt.PyJWK.from_dict(
            {**RSAAlgorithm.to_jwk(KEY.public_key(), as_dict=True), "kid": "k1"}
        )


def _token(claims: dict[str, Any], *, key: Any = KEY) -> str:
    now = int(time.time())
    body = {"iss": ISSUER, "iat": now, "exp": now + 900, "sub": str(USER), **claims}
    return jwt.encode(body, key, algorithm="RS256", headers={"kid": "k1"})


def _verifier(audience: str = "") -> HydraTokenVerifier:
    return HydraTokenVerifier(issuer=ISSUER, audience=audience, jwks=_Keys())  # type: ignore[arg-type]


def test_a_good_token_names_the_person_and_one_tenant() -> None:
    claims = _verifier().verify(_token({"tid": "acme", "sid": "s1", "amr": ["pwd"]}))
    assert (claims.user_id, claims.tenant_key, claims.session_id, claims.amr) == (
        USER,
        "acme",
        "s1",
        ("pwd",),
    )


def test_the_tenant_may_come_nested_under_ext() -> None:
    assert claims_of({"sub": str(USER), "ext": {"tid": "acme"}}).tenant_key == "acme"


@pytest.mark.parametrize(
    "claims",
    [
        {"tid": ""},
        {},
        {"tid": "acme", "iss": "https://elsewhere.example.test/"},
        {"tid": "acme", "exp": int(time.time()) - 3600},
        {"tid": "acme", "sub": "not-a-uuid"},
    ],
)
def test_bad_tokens_are_refused(claims: dict[str, Any]) -> None:
    with pytest.raises(UnauthorizedError):
        _verifier().verify(_token(claims))


def test_a_token_signed_with_another_key_is_refused() -> None:
    with pytest.raises(UnauthorizedError):
        _verifier().verify(_token({"tid": "acme"}, key=OTHER_KEY))


def test_the_audience_is_checked_when_configured() -> None:
    verifier = _verifier(audience="https://api.example.test")
    with pytest.raises(UnauthorizedError):
        verifier.verify(_token({"tid": "acme", "aud": "someone-else"}))
    assert (
        verifier.verify(_token({"tid": "acme", "aud": "https://api.example.test"})).tenant_key
        == "acme"
    )


def test_only_our_issuer_is_taken_for_a_platform_token() -> None:
    verifier = _verifier()
    assert verifier.issued_by_us(_token({"tid": "acme"}))
    assert not verifier.issued_by_us(
        _token({"tid": "acme", "iss": "https://login.microsoftonline.com/x/v2.0"})
    )
    assert not verifier.issued_by_us("not a token")


def _logout(**claims: Any) -> str:
    body = {
        "aud": "connect-bff",
        "events": {"http://schemas.openid.net/event/backchannel-logout": {}},
        "sid": "hydra-session",
        **claims,
    }
    return _token(body)


def test_a_logout_token_names_the_session_it_ends() -> None:
    sid, user = _verifier().verify_logout(_logout(), audience="connect-bff")
    assert (sid, user) == ("hydra-session", USER)


@pytest.mark.parametrize(
    "claims",
    [
        {"events": {}},
        {"nonce": "x"},
        {"aud": "another-client"},
    ],
)
def test_bad_logout_tokens_are_refused(claims: dict[str, Any]) -> None:
    with pytest.raises(UnauthorizedError):
        _verifier().verify_logout(_logout(**claims), audience="connect-bff")


def _settings(env: str = "local") -> Settings:
    vault = (
        {}
        if env == "local"
        else {
            "secret_store": "azure_key_vault",
            "key_vault_url": "https://v.vault.azure.net",
            "field_kek": "keyvault:https://v.vault.azure.net/keys/connect-field-kek",
        }
    )
    return Settings(_env_file=None, env=env, cors_origins="http://localhost:4173", **vault)  # type: ignore[call-arg, arg-type]


@pytest.mark.parametrize(
    ("asked", "goes_to"),
    [
        ("/app/sam?tab=hot", "/app/sam?tab=hot"),
        ("http://localhost:4173/app", "http://localhost:4173/app"),
        ("//evil.example.test/app", "/"),
        ("https://evil.example.test/app", "/"),
        ("/\\evil.example.test", "/"),
        ("javascript:alert(1)", "/"),
    ],
)
def test_only_our_own_return_addresses_are_followed(asked: str, goes_to: str) -> None:
    assert safe_return_to(asked, _settings()) == goes_to


def test_the_session_cookie_is_host_bound_outside_local() -> None:
    assert cookie_name(_settings()) == "connect-bff"
    assert cookie_name(_settings("prod")) == "__Host-connect-bff"


def test_pkce_uses_s256() -> None:
    verifier, challenge = pkce_pair()
    expected = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    assert challenge == expected and 43 <= len(verifier) <= 128
    assert UUID(str(USER))
