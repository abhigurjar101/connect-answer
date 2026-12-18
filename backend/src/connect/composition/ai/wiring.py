"""Which language model each AI employee uses, counted by the AI usage meter.

Azure OpenAI is used when its endpoint, key and deployment are all set. Otherwise Anthropic
is used for Sam when its key is set. With neither, Sam's Brain still works by hand and says
AI is not switched on. One function decides this for the API and the scheduler, so they
never disagree.

Every model handed to an AI employee is wrapped by the meter: each turn's tokens are
written to the platform database with the organization, the employee and the feature, and
an organization whose monthly limit is reached, with new work held by a person's choice,
gets no new conversation (work already started finishes).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from connect.ai.metering.application import MeteredLanguageModel
from connect.ai.metering.infrastructure import UsageMeter
from connect.ai.prompts.concierge import CONCIERGE_PROMPT_VERSION
from connect.integrations.llm.anthropic.client import AnthropicLanguageModel
from connect.integrations.llm.azure.client import AzureOpenAiLanguageModel
from connect.integrations.llm.groq.client import GroqLanguageModel
from connect.integrations.ports import LanguageModel
from connect.modules.outreach.infrastructure.writer import LlmWriter
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases

_meters: dict[str, UsageMeter] = {}


def usage_meter(settings: Settings) -> UsageMeter:
    """The process's one meter for a platform database: its queue and its held set."""
    url = settings.platform_database_url
    meter = _meters.get(url)
    if meter is None:
        meter = _meters[url] = UsageMeter(lambda: get_databases(settings).platform())
    return meter


@asynccontextmanager
async def running_usage_meter(settings: Settings) -> AsyncGenerator[UsageMeter]:
    """Run the meter's loop beside the host; on the way out the queue is written once
    more. Each host that hands models to AI employees runs this."""
    meter = usage_meter(settings)
    stop = asyncio.Event()
    task = asyncio.create_task(meter.run(stop=stop), name="ai-usage-meter")
    try:
        yield meter
    finally:
        stop.set()
        await task


def metered(
    model: LanguageModel,
    settings: Settings,
    *,
    provider: str,
    employee: str,
    feature: str,
    model_name: str = "",
    prompt_version: str = "",
) -> MeteredLanguageModel:
    meter = usage_meter(settings)
    return MeteredLanguageModel(
        model,
        recorder=meter,
        gate=meter,
        provider=provider,
        employee=employee,
        feature=feature,
        model_name=model_name,
        prompt_version=prompt_version,
    )


def _azure(settings: Settings) -> AzureOpenAiLanguageModel | None:
    model = AzureOpenAiLanguageModel(
        endpoint=settings.azure_openai_endpoint,
        api_key=settings.azure_openai_api_key,
        deployment=settings.azure_openai_deployment,
        api_version=settings.azure_openai_api_version,
    )
    return model if model.configured else None


def _groq(settings: Settings, *, model_name: str = "") -> GroqLanguageModel | None:
    chosen = model_name.strip() or settings.groq_model
    model = GroqLanguageModel(
        api_key=settings.groq_api_key,
        model=chosen,
        base_url=settings.groq_base_url,
    )
    return model if model.configured else None


def groq_model(
    settings: Settings,
    *,
    employee: str,
    feature: str,
    model_name: str = "",
    prompt_version: str = "",
) -> LanguageModel | None:
    """A metered GroqCloud model (text, JSON, tools, or Vision OCR)."""
    model = _groq(settings, model_name=model_name)
    if model is None:
        return None
    return metered(
        model,
        settings,
        provider="groq",
        employee=employee,
        feature=feature,
        model_name=model.model,
        prompt_version=prompt_version,
    )


def azure_model(
    settings: Settings,
    *,
    employee: str,
    feature: str,
    prompt_version: str = "",
    allow_groq: bool = False,
) -> LanguageModel | None:
    """Azure for work that may hold patient data. Groq only when a caller opts in."""
    model = _azure(settings)
    if model is not None:
        return metered(
            model,
            settings,
            provider="azure",
            employee=employee,
            feature=feature,
            model_name=settings.azure_openai_deployment,
            prompt_version=prompt_version,
        )
    if not allow_groq:
        return None
    return groq_model(
        settings,
        employee=employee,
        feature=feature,
        prompt_version=prompt_version,
    )


def outreach_model(settings: Settings) -> LanguageModel | None:
    chosen = azure_model(
        settings,
        employee="sam",
        feature="writing",
        allow_groq=settings.env == "local",
    )
    if chosen is not None:
        return chosen
    if settings.anthropic_api_key:
        return metered(
            AnthropicLanguageModel(
                api_key=settings.anthropic_api_key, model=settings.outreach_model
            ),
            settings,
            provider="anthropic",
            employee="sam",
            feature="writing",
            model_name=settings.outreach_model,
        )
    return None


def concierge_model(settings: Settings) -> LanguageModel:
    """The public website's concierge. Its calls belong to no organization."""
    if settings.anthropic_api_key:
        return metered(
            AnthropicLanguageModel(
                api_key=settings.anthropic_api_key, model=settings.concierge_model
            ),
            settings,
            provider="anthropic",
            employee="concierge",
            feature="website_chat",
            model_name=settings.concierge_model,
            prompt_version=CONCIERGE_PROMPT_VERSION,
        )
    # Groq for the website chat is a separate provider decision, not part of import release.
    if settings.env == "local":
        groq = groq_model(
            settings,
            employee="concierge",
            feature="website_chat",
            prompt_version=CONCIERGE_PROMPT_VERSION,
        )
        if groq is not None:
            return groq
    return metered(
        AnthropicLanguageModel(api_key=settings.anthropic_api_key, model=settings.concierge_model),
        settings,
        provider="anthropic",
        employee="concierge",
        feature="website_chat",
        model_name=settings.concierge_model,
        prompt_version=CONCIERGE_PROMPT_VERSION,
    )


def outreach_provider(settings: Settings) -> str:
    """ "azure", "groq", "anthropic" or "none", for logs and the status line."""
    if _azure(settings) is not None:
        return "azure"
    if settings.env == "local" and _groq(settings) is not None:
        return "groq"
    return "anthropic" if settings.anthropic_api_key else "none"


def build_writer(settings: Settings) -> LlmWriter | None:
    model = outreach_model(settings)
    return None if model is None else LlmWriter(model)
