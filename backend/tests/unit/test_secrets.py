"""Encrypting stored secrets and signing tokens."""

import pytest

from connect.platform.common.errors import ServiceUnavailableError
from connect.platform.security.secrets import (
    SecretBox,
    SecretError,
    build_secret_box,
    generate_key,
    require_secret_box,
)


def test_a_secret_round_trips_and_is_not_stored_in_the_clear() -> None:
    box = SecretBox(generate_key())
    sealed = box.encrypt("GOCSPX-a-client-secret")
    assert "GOCSPX" not in sealed
    assert box.decrypt(sealed) == "GOCSPX-a-client-secret"
    # Encrypting twice gives different text, so equal secrets cannot be spotted.
    assert box.encrypt("x") != box.encrypt("x")


def test_another_key_or_altered_data_cannot_open_it() -> None:
    sealed = SecretBox(generate_key()).encrypt("secret")
    with pytest.raises(SecretError):
        SecretBox(generate_key()).decrypt(sealed)
    box = SecretBox(generate_key())
    mine = box.encrypt("secret")
    with pytest.raises(SecretError):
        box.decrypt(mine[:-4] + "AAAA")


def test_a_new_key_in_front_still_opens_data_made_with_the_old_one() -> None:
    old, new = generate_key(), generate_key()
    sealed = SecretBox(old).encrypt("secret")
    rotated = SecretBox(f"{new}, {old}")
    assert rotated.decrypt(sealed) == "secret"
    # New data uses the first key, so the old key can be dropped later.
    assert SecretBox(new).decrypt(rotated.encrypt("later")) == "later"
    with pytest.raises(SecretError):
        SecretBox(old).decrypt(rotated.encrypt("later"))


def test_a_signature_verifies_only_for_its_purpose_and_message() -> None:
    box = SecretBox(generate_key())
    signature = box.sign("unsubscribe", "tenant.lead")
    assert box.verify("unsubscribe", "tenant.lead", signature)
    assert not box.verify("google-state", "tenant.lead", signature)
    assert not box.verify("unsubscribe", "tenant.other", signature)
    assert not box.verify("unsubscribe", "tenant.lead", signature[:-2] + "AA")
    # A signature from a link can hold anything: text that is not ASCII is refused, not
    # an error.
    assert not box.verify("unsubscribe", "tenant.lead", "é" * len(signature))
    assert not box.verify("unsubscribe", "tenant.lead", "\ud800")
    assert not SecretBox(generate_key()).verify("unsubscribe", "tenant.lead", signature)


def test_a_bad_key_is_refused_and_a_missing_one_switches_the_feature_off() -> None:
    with pytest.raises(ValueError):
        SecretBox("not a key")
    with pytest.raises(ValueError):
        SecretBox("  ")
    assert build_secret_box("") is None
    with pytest.raises(ServiceUnavailableError, match="not switched on"):
        require_secret_box(None)
    assert require_secret_box(SecretBox(generate_key())) is not None
