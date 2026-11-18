"""Which language model Sam uses.

Azure OpenAI is used when its endpoint, key and deployment are all set. Otherwise Anthropic
is used when its key is set. With neither, Sam's Brain still works by hand and says AI is
not switched on. One function decides this for the API and the scheduler, so they never
disagree.
"""

from __future__ import annotations

from connect.integrations.llm.anthropic.client import AnthropicLanguageModel
from connect.integrations.llm.azure.client import AzureOpenAiLanguageModel
from connect.integrations.ports import LanguageModel
from connect.modules.outreach.infrastructure.writer import LlmWriter
from connect.platform.config.settings import Settings


def azure_model(settings: Settings) -> AzureOpenAiLanguageModel | None:
    model = AzureOpenAiLanguageModel(
        endpoint=settings.azure_openai_endpoint,
        api_key=settings.azure_openai_api_key,
        deployment=settings.azure_openai_deployment,
        api_version=settings.azure_openai_api_version,
    )
    return model if model.configured else None


def outreach_model(settings: Settings) -> LanguageModel | None:
    chosen = azure_model(settings)
    if chosen is not None:
        return chosen
    if settings.anthropic_api_key:
        return AnthropicLanguageModel(
            api_key=settings.anthropic_api_key, model=settings.outreach_model
        )
    return None


def outreach_provider(settings: Settings) -> str:
    """ "azure", "anthropic" or "none", for logs and the status line."""
    if azure_model(settings) is not None:
        return "azure"
    return "anthropic" if settings.anthropic_api_key else "none"


def build_writer(settings: Settings) -> LlmWriter | None:
    model = outreach_model(settings)
    return None if model is None else LlmWriter(model)
