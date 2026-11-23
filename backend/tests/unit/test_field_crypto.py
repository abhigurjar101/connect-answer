"""Field encryption (D38): sealing a value to its place, and wrapping data keys."""

import os
from pathlib import Path
from uuid import uuid4

import pytest

from connect.platform.config.settings import Settings
from connect.platform.persistence.field_keys import build_key_wrapper
from connect.platform.secrets.store import LocalSecretStore, MemorySecretStore
from connect.platform.security.field_crypto import (
    FieldCipher,
    FieldCryptoError,
    LocalKeyWrapper,
    new_data_key,
    place,
)

WHERE = place("tenant_profiles", "tax_id", "t1")


def _cipher() -> FieldCipher:
    key_id = uuid4()
    return FieldCipher(active_id=key_id, keys={key_id: new_data_key()})


def test_a_sealed_value_opens_in_its_place_only() -> None:
    cipher = _cipher()
    sealed = cipher.seal("12-3456789", WHERE)
    assert b"12-3456789" not in sealed
    assert cipher.open(sealed, WHERE) == "12-3456789"
    for elsewhere in (
        place("tenant_profiles", "tax_id", "t2"),
        place("app_user", "phone", "t1"),
    ):
        with pytest.raises(FieldCryptoError, match="does not open here"):
            cipher.open(sealed, elsewhere)


def test_the_same_value_seals_differently_each_time() -> None:
    cipher = _cipher()
    assert cipher.seal("+17035550142", WHERE) != cipher.seal("+17035550142", WHERE)


def test_an_altered_or_foreign_value_does_not_open() -> None:
    cipher = _cipher()
    sealed = bytearray(cipher.seal("+17035550142", WHERE))
    sealed[-1] ^= 1
    with pytest.raises(FieldCryptoError):
        cipher.open(bytes(sealed), WHERE)
    with pytest.raises(FieldCryptoError, match="does not have"):
        cipher.open(_cipher().seal("x", WHERE), WHERE)
    with pytest.raises(FieldCryptoError, match="not a sealed value"):
        cipher.open(b"plain text", WHERE)


def test_old_keys_keep_opening_after_a_new_one_is_active() -> None:
    old = _cipher()
    sealed = old.seal("12-3456789", WHERE)
    new_id = uuid4()
    rotated = FieldCipher(active_id=new_id, keys={**old.keys, new_id: new_data_key()})
    assert rotated.open(sealed, WHERE) == "12-3456789"
    assert rotated.seal("x", WHERE)[1:17] == new_id.bytes


def test_data_keys_are_wrapped_and_tied_to_their_kek() -> None:
    wrapper = LocalKeyWrapper(os.urandom(32), reference="secret:platform/field-kek")
    data_key = new_data_key()
    wrapped = wrapper.wrap(data_key)
    assert data_key not in wrapped
    assert wrapper.unwrap("secret:platform/field-kek", wrapped) == data_key
    with pytest.raises(FieldCryptoError, match="wrapped by"):
        wrapper.unwrap("secret:other", wrapped)
    other = LocalKeyWrapper(os.urandom(32), reference="secret:platform/field-kek")
    with pytest.raises(FieldCryptoError, match="could not be unwrapped"):
        other.unwrap("secret:platform/field-kek", wrapped)


def test_local_development_makes_its_own_kek(tmp_path: Path) -> None:
    store = LocalSecretStore(tmp_path / "secrets.json")
    settings = Settings(env="local")
    first = build_key_wrapper(settings, store)
    second = build_key_wrapper(settings, store)
    wrapped = first.wrap(new_data_key())
    assert second.unwrap(first.reference, wrapped)  # the same KEK, kept in the store


def test_dev_never_invents_a_missing_kek() -> None:
    with pytest.raises(RuntimeError, match="field KEK secret"):
        build_key_wrapper(Settings(env="dev"), MemorySecretStore())


def test_a_key_vault_kek_needs_the_adapter() -> None:
    settings = Settings(env="dev", field_kek="keyvault:https://kv.example/keys/kek")
    with pytest.raises(RuntimeError, match="no Key Vault key wrapper"):
        build_key_wrapper(settings, MemorySecretStore())
