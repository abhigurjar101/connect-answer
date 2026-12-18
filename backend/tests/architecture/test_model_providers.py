"""Patient data goes only to the approved model provider (audit row C0425).

Hosts that hand patient data to a language model (Intake, knowledge, AI agents, copilot,
the compliance report reader, Scribe, the order desk summary) build their model only
through `connect.composition.ai.wiring.azure_model`: the Azure OpenAI deployment in our own
subscription. Anthropic is allowed in exactly two places, both listed below:

- Sam's writing fallback (`outreach_model`, used through `build_writer`): marketing and
  outreach copy, written when Azure is not set up.
- The public website chat (`concierge_model`): visitors' questions, no organization's
  records.

The static half reads the source with `ast` (no imports run); the runtime half builds
the models with settings where both providers are configured and inspects what comes back.
"""

from __future__ import annotations

import ast
from pathlib import Path

from connect.composition.ai.agents import agents_model
from connect.composition.ai.copilot import copilot_model
from connect.composition.ai.wiring import azure_model, build_writer, concierge_model, outreach_model
from connect.integrations.llm.anthropic.client import AnthropicLanguageModel
from connect.integrations.llm.azure.client import AzureOpenAiLanguageModel
from connect.integrations.ports import LanguageModel
from connect.platform.config.settings import Settings
from testsupport import ROOT

SRC = ROOT / "backend" / "src" / "connect"

# The only place a vendor model client is constructed.
MODEL_FACTORY = "composition/ai/wiring.py"

# The reviewed exceptions: the functions in composition/ai/wiring.py that may build Anthropic, and
# the only files that may call them. Adding to this list needs a privacy review (and a BAA).
ANTHROPIC_FUNCTIONS = {"outreach_model", "concierge_model"}
ANTHROPIC_CALLERS = {
    # Sam's writing (outreach copy), API and scheduler.
    "build_writer": {"composition/ai/wiring.py", "hosts/api/app.py", "hosts/scheduler/outreach.py"},
    "outreach_model": {"composition/ai/wiring.py"},
    # The public website chat.
    "concierge_model": {"hosts/api/app.py"},
}

# Hosts that handle patient data. Each must build its model with azure_model and must not
# touch the Anthropic exceptions.
PATIENT_DATA_HOSTS = {
    "composition/intake/wiring.py": "intake",
    "composition/intake/browser.py": "intake",
    "composition/knowledge/wiring.py": "knowledge",
    "composition/ai/agents.py": "ai_agents",
    "composition/ai/copilot.py": "copilot",
    "composition/compliance/wiring.py": "compliance",
    "composition/orders/desk.py": "orders",
}

VENDOR_MODULES = ("anthropic", "openai")


def _sources() -> list[tuple[str, ast.Module]]:
    found: list[tuple[str, ast.Module]] = []
    for path in sorted(SRC.rglob("*.py")):
        relative = path.relative_to(SRC).as_posix()
        if "/tests/" in f"/{relative}":
            continue
        found.append((relative, ast.parse(path.read_text(encoding="utf-8"))))
    return found


def _imported_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
    return names


def _called_names(tree: ast.Module) -> set[str]:
    called: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                called.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                called.add(node.func.attr)
    return called


def test_only_the_model_factory_builds_vendor_model_clients() -> None:
    offenders: list[str] = []
    for relative, tree in _sources():
        if relative.startswith("integrations/llm/") or relative.startswith("integrations/vectors/"):
            continue
        imported = _imported_names(tree)
        for name in imported:
            root = name.split(".")[0]
            if root in VENDOR_MODULES:
                offenders.append(f"{relative} imports the vendor SDK {name}")
            if name.startswith("connect.integrations.llm.anthropic") and relative != MODEL_FACTORY:
                offenders.append(f"{relative} imports the Anthropic client")
            if name.startswith("connect.integrations.llm.azure") and relative != MODEL_FACTORY:
                offenders.append(f"{relative} imports the Azure model client directly")
    assert offenders == []


def test_anthropic_is_built_only_in_the_two_listed_functions() -> None:
    tree = ast.parse((SRC / MODEL_FACTORY).read_text(encoding="utf-8"))
    builders: set[str] = set()
    for function in (n for n in tree.body if isinstance(n, ast.FunctionDef)):
        if "AnthropicLanguageModel" in _called_names(ast.Module(body=[function], type_ignores=[])):
            builders.add(function.name)
    assert builders == ANTHROPIC_FUNCTIONS


def test_the_anthropic_exceptions_are_called_only_from_the_listed_places() -> None:
    seen: dict[str, set[str]] = {name: set() for name in ANTHROPIC_CALLERS}
    for relative, tree in _sources():
        called = _called_names(tree)
        for name in ANTHROPIC_CALLERS:
            if name in called:
                seen[name].add(relative)
    for name, allowed in ANTHROPIC_CALLERS.items():
        assert seen[name] <= allowed, f"{name} is called from {sorted(seen[name] - allowed)}"


def test_patient_data_hosts_build_their_model_only_with_azure_model() -> None:
    for relative, employee in PATIENT_DATA_HOSTS.items():
        tree = ast.parse((SRC / relative).read_text(encoding="utf-8"))
        called = _called_names(tree)
        imported = _imported_names(tree)
        assert "azure_model" in called, relative
        assert not (called & set(ANTHROPIC_CALLERS)), relative
        assert not any("anthropic" in name.lower() for name in imported), relative
        employees = {
            keyword.value.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "azure_model"
            for keyword in node.keywords
            if keyword.arg == "employee" and isinstance(keyword.value, ast.Constant)
        }
        assert employees == {employee}, relative


# Runtime: build the models with settings where both providers are configured.


def _settings(**changes: str) -> Settings:
    return Settings(_env_file=None, env="local", **changes)  # type: ignore[call-arg]


BOTH = {
    "azure_openai_endpoint": "https://example-test.openai.azure.com/",
    "azure_openai_api_key": "test-azure-key-0000000000",
    "azure_openai_deployment": "gpt-4o-mini",
    "anthropic_api_key": "test-anthropic-key",
}


def _vendor(model: LanguageModel | None) -> object:
    inner = getattr(model, "inner", model)
    return type(inner)


def test_patient_data_models_are_azure_when_both_providers_are_configured() -> None:
    settings = _settings(**BOTH)
    for employee in ("intake", "knowledge", "copilot", "compliance", "scribe", "orders"):
        assert _vendor(azure_model(settings, employee=employee, feature="x")) is (
            AzureOpenAiLanguageModel
        )
    assert _vendor(copilot_model(settings)) is AzureOpenAiLanguageModel
    assert _vendor(agents_model(settings)[0]) is AzureOpenAiLanguageModel


def test_patient_data_models_never_fall_back_to_anthropic() -> None:
    settings = _settings(anthropic_api_key="test-anthropic-key")
    assert azure_model(settings, employee="intake", feature="documents") is None
    assert _vendor(copilot_model(settings)) is not AnthropicLanguageModel
    assert _vendor(agents_model(settings)[0]) is not AnthropicLanguageModel
    # The listed exceptions are the only Anthropic users.
    assert _vendor(outreach_model(settings)) is AnthropicLanguageModel
    assert _vendor(concierge_model(settings)) is AnthropicLanguageModel
    assert build_writer(settings) is not None


def test_patient_data_models_never_fall_back_to_groq() -> None:
    settings = _settings(groq_api_key="gsk_test_key_0000000000")
    for employee in ("intake", "knowledge", "copilot", "compliance", "orders"):
        assert azure_model(settings, employee=employee, feature="x") is None
    opted_in = azure_model(settings, employee="intake", feature="documents", allow_groq=True)
    assert opted_in is not None


def test_the_listed_hosts_exist() -> None:
    for relative in (*PATIENT_DATA_HOSTS, MODEL_FACTORY):
        assert Path(SRC / relative).is_file(), relative
