"""The developer factory's merge lanes and edit guard (scripts/factory, .ai/factory/lanes.toml)."""

import importlib
import io
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[3]
FACTORY = ROOT / "scripts" / "factory"


def _load(name: str) -> ModuleType:
    if str(FACTORY) not in sys.path:
        sys.path.insert(0, str(FACTORY))
    return importlib.import_module(name)


lanes = _load("lanes")
guard = _load("guard")
POLICY = lanes.load_policy()


def _lane(*paths: str, status: str = "M", base_folders: set[str] | None = None) -> str:
    exists = None if base_folders is None else (lambda folder: folder in base_folders)
    return lanes.classify([(status, p) for p in paths], POLICY, exists).lane


@pytest.mark.parametrize(
    "path",
    [
        "database/tenant/migrations/versions/t_0042_add.py",
        "backend/src/connect/platform/tenancy/context.py",
        "backend/src/connect/platform/security/field_crypto.py",
        "backend/src/connect/hosts/bff/app.py",
        "backend/src/connect/modules/billing/domain/claim.py",
        "backend/src/connect/integrations/payments/stripe.py",
        "backend/src/connect/ai/tools/send_fax.py",
        "azure-pipelines.yml",
        "backend/tests/isolation/test_rls.py",
        ".ai/factory/lanes.toml",
    ],
)
def test_red_areas_are_red(path: str) -> None:
    assert _lane(path) == "red"


@pytest.mark.parametrize(
    "path",
    [
        "contracts/openapi.json",
        "uv.lock",
        "backend/src/connect/ai/prompts/concierge.py",
        "backend/src/connect/modules/crm/application/leads.py",
        "ui/apps/main-web/src/features/crm/List.tsx",
        "AIDocs/12-Modernization.zip",
    ],
)
def test_unmatched_and_amber_areas_are_amber(path: str) -> None:
    assert _lane(path) == "amber"


def test_docs_and_tests_only_are_green() -> None:
    assert (
        _lane(
            "AIDocs/04-Modules/crm.md",
            "backend/tests/unit/test_alert_rules.py",
            "backend/src/connect/modules/crm/tests/test_leads.py",
        )
        == "green"
    )


def test_strictest_file_decides() -> None:
    # A one-line fix in billing next to docs is still red.
    billing = "backend/src/connect/modules/billing/x.py"
    assert _lane("AIDocs/04-Modules/billing.md", billing) == "red"


def test_new_module_is_amber_even_for_its_tests() -> None:
    path = "backend/src/connect/modules/referrals/tests/test_rules.py"
    assert _lane(path, status="A", base_folders={"backend/src/connect/modules/crm"}) == "amber"
    assert _lane(path, status="A", base_folders={"backend/src/connect/modules/referrals"}) == (
        "green"
    )


def test_protected_paths_are_reported() -> None:
    result = lanes.classify([("M", "backend/tests/architecture/test_boundaries.py")], POLICY)
    assert result.protected == ["backend/tests/architecture/test_boundaries.py"]


def _guard(monkeypatch: pytest.MonkeyPatch, tool: str, path: Path) -> int:
    event = {"tool_name": tool, "tool_input": {"file_path": str(path)}}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event)))
    return guard.main()


def test_guard_blocks_edits_to_protected_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    target = ROOT / "backend" / "tests" / "isolation" / "test_rls.py"
    assert _guard(monkeypatch, "Edit", target) == 2
    assert _guard(monkeypatch, "Write", ROOT / ".ai" / "factory" / "lanes.toml") == 2


def test_guard_allows_ordinary_code_and_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    code = ROOT / "backend" / "src" / "connect" / "modules" / "crm" / "x.py"
    assert _guard(monkeypatch, "Edit", code) == 0
    assert _guard(monkeypatch, "Read", ROOT / "backend" / "tests" / "isolation" / "x.py") == 0


def test_guard_protects_paths_inside_an_agent_worktree(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    worktree = tmp_path / "wt"
    (worktree / "backend" / "tests" / "isolation").mkdir(parents=True)
    (worktree / ".git").write_text("gitdir: elsewhere", encoding="utf-8")
    target = worktree / "backend" / "tests" / "isolation" / "test_rls.py"
    assert _guard(monkeypatch, "Edit", target) == 2
    assert _guard(monkeypatch, "Edit", worktree / "backend" / "src" / "x.py") == 0
