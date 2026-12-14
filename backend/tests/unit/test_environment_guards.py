"""Test and production are kept apart, and Knowledge reads policies through the one model
gateway (feature audit 2026-12-07, wave 3 verification). Only test values are used; no
model is called."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from connect.ai.metering.application import MeteredLanguageModel
from connect.composition.knowledge.wiring import policy_reader
from connect.modules.knowledge.application.reader import ModelPolicyReader
from connect.modules.knowledge.infrastructure.local_reader import LocalPolicyReader
from connect.platform.config.settings import Settings

AZURE = {
    "azure_openai_endpoint": "https://example-test.openai.azure.com",
    "azure_openai_api_key": "test-only-key",
    "azure_openai_deployment": "test-deployment",
}


def _settings(**values: Any) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def test_sends_are_held_on_a_developers_machine_unless_asked_for() -> None:
    assert _settings(env="local").sends_held
    assert not _settings(env="local", local_live_sends=True).sends_held
    assert not _settings(env="dev").sends_held


def test_the_sign_in_bypass_works_only_on_a_developers_machine() -> None:
    assert _settings(env="local", auth_dev_bypass=True).auth_dev_bypass_active
    with pytest.raises(ValidationError, match="only when CONNECT_ENV=local"):
        _settings(env="dev", auth_dev_bypass=True)


def test_the_local_secret_store_never_runs_in_stage_or_production() -> None:
    with pytest.raises(ValidationError, match="local and dev"):
        _settings(env="prod", secret_store="local")


def test_policies_are_read_through_the_metered_model_gateway() -> None:
    reader = policy_reader(_settings(env="dev", **AZURE))
    assert isinstance(reader, ModelPolicyReader)
    assert isinstance(reader._model, MeteredLanguageModel)  # pyright: ignore[reportPrivateUsage]
    # Without the organization's model, a developer's machine reads with the local reader,
    # and anywhere else nothing reads policies.
    assert isinstance(policy_reader(_settings(env="local")), LocalPolicyReader)
    assert policy_reader(_settings(env="dev")) is None
