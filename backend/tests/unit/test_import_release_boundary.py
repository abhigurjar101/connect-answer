"""Regression tests for the import release boundary (approved 17 December 2026).

Design: AIDocs/testing/import-release-design.md
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest

from connect.composition.importing.wiring import (
    build_document_summarizer,
    build_importing_model,
    build_malware_scanner,
    build_object_store,
)
from connect.integrations.llm.groq.client import GroqLanguageModel
from connect.integrations.storage.local_fs import LocalFsObjectStore
from connect.modules.importing.tests.test_document_summary import _Model, _service, _upload
from connect.platform.common.errors import ConflictError, NotFoundError, ServiceUnavailableError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings

_KV = "https://kv-synth.vault.azure.net/"
_KEK = f"keyvault:{_KV}keys/kek"
_GROQ = "gsk_synth_key_for_test"
_FEATURES = ("summary", "summary_vision", "mapping", "ocr_extraction")
_SYNTH = b"Company: Synth Corp\nContact: synth@example.test\nNotes: synthetic only.\n"


def _cloud(env: str, **kw: Any) -> Settings:
    """Minimal valid settings for prod or stage; keyword overrides replace defaults."""
    base: dict[str, Any] = dict(
        env=env,
        secret_store="azure_key_vault",
        key_vault_url=_KV,
        field_kek=_KEK,
        groq_api_key=_GROQ,
        azure_openai_endpoint="",
        azure_openai_api_key="",
        azure_openai_deployment="",
        anthropic_api_key="",
        openai_api_key="",
        gemini_api_key="",
        clamav_host="",
    )
    base.update(kw)
    return Settings(**base)


@pytest.mark.parametrize("env", ["prod", "stage"])
@pytest.mark.parametrize("feature", _FEATURES)
def test_groq_is_used_in_prod_or_stage_when_azure_absent(env: str, feature: str) -> None:
    """With no Azure model, prod and stage use the configured Groq key for imports."""
    model = build_importing_model(_cloud(env), feature=feature)
    assert model is not None
    assert isinstance(getattr(model, "inner", model), GroqLanguageModel)


def test_local_groq_usable_for_all_import_features() -> None:
    """Local dev selects Groq for every import feature when Azure is absent."""
    s = Settings(env="local", groq_api_key=_GROQ, azure_openai_endpoint="")
    for feature in _FEATURES:
        m = build_importing_model(s, feature=feature)
        assert m is not None, feature
        assert isinstance(getattr(m, "inner", m), GroqLanguageModel), feature


def test_groq_wins_over_azure_for_import_features_when_both_are_set() -> None:
    """A production demo with a Groq key uses Groq for imports even if Azure is configured."""
    s = _cloud(
        "prod",
        azure_openai_endpoint="https://synth.openai.azure.com",
        azure_openai_api_key="az_synth",
        azure_openai_deployment="gpt-4o-synth",
    )
    for feature in _FEATURES:
        m = build_importing_model(s, feature=feature)
        assert m is not None, feature
        assert isinstance(getattr(m, "inner", m), GroqLanguageModel), feature
        assert getattr(m, "_provider", "") == "groq", feature


@pytest.mark.parametrize("env", ["prod", "stage"])
def test_cloud_document_summary_is_extractive_without_groq_or_opt_in(
    env: str,
) -> None:
    """Without a Groq key or the opt-in flag, stage/prod summaries stay extractive."""
    s = _cloud(
        env,
        groq_api_key="",
        azure_openai_endpoint="https://synth.openai.azure.com",
        azure_openai_api_key="az_synth",
        azure_openai_deployment="gpt-4o-synth",
        import_llm_summary_enabled=False,
    )
    summarizer = build_document_summarizer(s)
    assert summarizer.uses_language_model is False


@pytest.mark.parametrize("env", ["prod", "stage"])
def test_cloud_document_summary_llm_opt_in_wires_azure(env: str) -> None:
    s = _cloud(
        env,
        azure_openai_endpoint="https://synth.openai.azure.com",
        azure_openai_api_key="az_synth",
        azure_openai_deployment="gpt-4o-synth",
        import_llm_summary_enabled=True,
    )
    summarizer = build_document_summarizer(s)
    assert summarizer.uses_language_model is True
    # The Groq key on this cloud fixture is the import model, including summaries.
    model = build_importing_model(s, feature="summary")
    assert model is not None
    assert getattr(model, "_provider", "") == "groq"


async def test_prod_no_scanner_fails_closed_at_scan_not_at_construction() -> None:
    """Given no ClamAV host in prod, host construction succeeds but scan() raises."""
    scanner = build_malware_scanner(_cloud("prod"))  # must not raise
    with pytest.raises(ServiceUnavailableError):
        await scanner.scan(data=b"synthetic", filename="synth.txt")


@pytest.mark.parametrize("env", ["prod", "stage"])
async def test_missing_azure_storage_uses_local_disk(env: str) -> None:
    settings = _cloud(env, imports_storage_account_url="", azure_blob_account_url="")
    store = build_object_store(settings)
    assert isinstance(store, LocalFsObjectStore)
    await store.delete(key=f"synthetic/{uuid4()}.txt")


async def test_expired_import_job_blocked_before_model_invocation() -> None:
    """An import job whose retention has expired must raise before the model is called."""
    tid = uuid4()
    model = _Model()
    repo, _, coordinator, service = await _service(model)
    job, rec, actor = await _upload(coordinator, tid, _SYNTH, "synth.txt")
    repo.jobs[job.id] = replace(
        repo.jobs[job.id], retention_expires_at=utcnow() - timedelta(hours=1)
    )
    with pytest.raises((ConflictError, NotFoundError)):
        await service.summarize_file(tenant_id=tid, job_id=job.id, file_id=rec.id, actor_id=actor)
    assert not model.prompts


def test_azure_storage_module_defaults_include_universal_imports_container() -> None:
    """Importer default container must be provisioned with the shared storage account."""
    from pathlib import Path

    tf = (
        Path(__file__).resolve().parents[3]
        / "infrastructure"
        / "providers"
        / "azure"
        / "modules"
        / "storage"
        / "main.tf"
    )
    text = tf.read_text(encoding="utf-8")
    assert 'default = ["tenant-files", "universal-imports"]' in text


async def test_summary_not_cached_and_audit_contains_only_metadata() -> None:
    """Each request hits the model; audit events hold metadata only, never document text."""
    tid = uuid4()
    model = _Model()
    repo, _, coordinator, service = await _service(model)
    job, rec, actor = await _upload(coordinator, tid, _SYNTH, "synth.txt")
    for _ in range(2):
        await service.summarize_file(tenant_id=tid, job_id=job.id, file_id=rec.id, actor_id=actor)
    assert len(model.prompts) == 2
    events = [a for a in repo.audits if a.action == "import.file_summarized"]
    assert len(events) == 2
    for ev in events:
        assert ev.details.keys() == {
            "file_id",
            "source",
            "text_source",
            "characters_read",
            "document_type",
        }
        assert ev.details["file_id"] == str(rec.id)
        assert "Synth Corp" not in str(ev.details)
        assert "synth@example.test" not in str(ev.details)
