import pytest

from connect.platform.config.settings import Settings


def make(env: str, url: str) -> Settings:
    vault = (
        {}
        if env == "local"
        else {
            "secret_store": "azure_key_vault",
            "key_vault_url": "https://example.vault.azure.net",
            "field_kek": "keyvault:https://example.vault.azure.net/keys/connect-field-kek",
        }
    )
    return Settings(_env_file=None, env=env, api_public_url=url, **vault)  # type: ignore[call-arg, arg-type]


def test_local_may_use_localhost() -> None:
    assert make("local", "http://localhost:8000").api_public_url_usable


@pytest.mark.parametrize(
    "url", ["http://localhost:8000", "http://127.0.0.1:8000", "", "http://x.localhost"]
)
def test_production_refuses_a_local_address(url: str) -> None:
    assert not make("prod", url).api_public_url_usable


def test_production_accepts_a_real_address() -> None:
    assert make("prod", "https://api.connectanswer.com").api_public_url_usable
