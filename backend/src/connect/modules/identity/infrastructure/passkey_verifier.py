"""WebAuthn checks with py_webauthn (Duo Labs, BSD-3-Clause), for one relying party (D40).

Passkeys are made and used only on our own web origins, with the sign-in domain as the
relying party id. User verification is required both times: the device checks the person
(fingerprint, face or PIN), which is why a passkey alone is enough to sign in. Attestation
is not asked for: we trust the key, not the make of the device.
"""

from __future__ import annotations

import json
from typing import Any

from webauthn import (
    base64url_to_bytes,
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AttestationConveyancePreference,
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from connect.modules.identity.domain.passkey import NewCredential
from connect.platform.common.errors import ServiceUnavailableError, ValidationError
from connect.platform.config.settings import Settings

RP_NAME = "Connect Answer"
TIMEOUT_MS = 5 * 60 * 1000
_TRANSPORTS = frozenset({"ble", "cable", "hybrid", "internal", "nfc", "smart-card", "usb"})
_NOT_ACCEPTED = "that passkey could not be checked. Try again"


def passkey_verifier(settings: Settings) -> WebAuthnVerifier:
    """The relying party these settings name. Unavailable when none of our web origins sits
    on its domain."""
    if not settings.passkey_rp or not settings.passkey_origins:
        raise ServiceUnavailableError("passkeys are not set up here")
    return WebAuthnVerifier(rp_id=settings.passkey_rp, origins=settings.passkey_origins)


class WebAuthnVerifier:
    def __init__(self, *, rp_id: str, origins: list[str]) -> None:
        if not rp_id or not origins:
            raise ValueError("a passkey relying party needs an id and at least one origin")
        self._rp_id = rp_id
        self._origins = origins

    def creation_options(
        self,
        *,
        user_handle: bytes,
        user_name: str,
        display_name: str,
        challenge: bytes,
        exclude: list[bytes],
    ) -> dict[str, Any]:
        options = generate_registration_options(
            rp_id=self._rp_id,
            rp_name=RP_NAME,
            user_id=user_handle,
            user_name=user_name,
            user_display_name=display_name,
            challenge=challenge,
            timeout=TIMEOUT_MS,
            attestation=AttestationConveyancePreference.NONE,
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.REQUIRED,
                user_verification=UserVerificationRequirement.REQUIRED,
            ),
            exclude_credentials=[PublicKeyCredentialDescriptor(id=item) for item in exclude],
        )
        return json.loads(options_to_json(options))

    def verify_creation(self, credential: dict[str, Any], *, challenge: bytes) -> NewCredential:
        try:
            verified = verify_registration_response(
                credential=credential,
                expected_challenge=challenge,
                expected_rp_id=self._rp_id,
                expected_origin=self._origins,
                require_user_verification=True,
            )
        except (WebAuthnException, KeyError, TypeError, ValueError) as exc:
            raise ValidationError(_NOT_ACCEPTED) from exc
        response = credential.get("response")
        listed = response.get("transports") if isinstance(response, dict) else None
        transports = tuple(
            item for item in (listed or []) if isinstance(item, str) and item in _TRANSPORTS
        )
        return NewCredential(
            credential_id=verified.credential_id,
            public_key=verified.credential_public_key,
            sign_count=verified.sign_count,
            transports=transports,
            backed_up=verified.credential_backed_up,
        )

    def request_options(self, *, challenge: bytes) -> dict[str, Any]:
        # No list of keys: the device offers the passkeys it holds for this site, so the
        # page never learns which people have one.
        options = generate_authentication_options(
            rp_id=self._rp_id,
            challenge=challenge,
            timeout=TIMEOUT_MS,
            user_verification=UserVerificationRequirement.REQUIRED,
        )
        return json.loads(options_to_json(options))

    def credential_id(self, credential: dict[str, Any]) -> bytes:
        raw = credential.get("rawId") or credential.get("id")
        if not isinstance(raw, str) or not raw or len(raw) > 2048:
            raise ValidationError(_NOT_ACCEPTED)
        try:
            return base64url_to_bytes(raw)
        except (ValueError, TypeError) as exc:
            raise ValidationError(_NOT_ACCEPTED) from exc

    def verify_assertion(
        self,
        credential: dict[str, Any],
        *,
        challenge: bytes,
        public_key: bytes,
        sign_count: int,
        user_handle: bytes,
    ) -> int:
        response = credential.get("response")
        handle = response.get("userHandle") if isinstance(response, dict) else None
        try:
            if handle and base64url_to_bytes(handle) != user_handle:
                raise ValidationError(_NOT_ACCEPTED)
            verified = verify_authentication_response(
                credential=credential,
                expected_challenge=challenge,
                expected_rp_id=self._rp_id,
                expected_origin=self._origins,
                credential_public_key=public_key,
                credential_current_sign_count=sign_count,
                require_user_verification=True,
            )
        except (WebAuthnException, KeyError, TypeError, ValueError) as exc:
            raise ValidationError(_NOT_ACCEPTED) from exc
        return verified.new_sign_count
