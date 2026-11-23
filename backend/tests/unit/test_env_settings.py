"""scripts/infra/env_settings.py: the ids from the Azure owner's reply, checked and written
to a git-ignored tfvars file."""

import importlib.util
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location(
    "env_settings", ROOT / "scripts" / "infra" / "env_settings.py"
)
assert _spec is not None and _spec.loader is not None
env_settings = importlib.util.module_from_spec(_spec)
sys.modules["env_settings"] = env_settings
_spec.loader.exec_module(env_settings)

SUB = "11111111-1111-4111-8111-111111111111"
TENANT = "22222222-2222-4222-8222-222222222222"
ADMINS = "33333333-3333-4333-8333-333333333333"
PG = "44444444-4444-4444-8444-444444444444"
BUILD = "55555555-5555-4555-8555-555555555555"
ME = "66666666-6666-4666-8666-666666666666"


def _settings(**changes: Any) -> Any:
    values: dict[str, Any] = {
        "subscription_id": SUB.upper(),
        "tenant_id": TENANT,
        "platform_admins_group": ADMINS,
        "postgres_admins_group": PG,
        "build_principal": BUILD,
        "budget_emails": ["Ops@Example.com", "ops@example.com", "finance@example.com"],
    }
    values.update(changes)
    return env_settings.parse("dev", **values)


def test_values_are_cleaned_and_rendered() -> None:
    body = env_settings.render(_settings())
    assert f'subscription_id = "{SUB}"' in body
    assert f'aks_admin_group_object_ids    = ["{ADMINS}"]' in body
    assert f'secrets_officer_principal_ids = ["{ADMINS}"]' in body
    assert f'postgres_entra_admin_object_id      = "{PG}"' in body
    assert 'postgres_entra_admin_principal_name = "sg-connect-dev-postgres-admins"' in body
    assert f'acr_push_principal_ids = ["{BUILD}"]' in body
    assert 'budget_contact_emails = ["ops@example.com", "finance@example.com"]' in body
    assert "budget_amount         = 400" in body
    assert "log_analytics_create" not in body


def test_reusing_a_log_analytics_workspace() -> None:
    workspace = (
        f"/subscriptions/{SUB}/resourceGroups/TFA-dev-group/providers/"
        "Microsoft.OperationalInsights/workspaces/law-shared"
    )
    body = env_settings.render(_settings(log_analytics_workspace_id=workspace))
    assert "log_analytics_create      = false" in body
    assert workspace in body


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"subscription_id": "not-a-guid"}, "subscription id"),
        ({"tenant_id": "00000000-0000-0000-0000-000000000000"}, "tenant id"),
        ({"budget_emails": []}, "budget-email"),
        ({"budget_emails": ["nobody"]}, "not an email"),
        ({"budget": 0}, "positive"),
        ({"postgres_admins_group": ADMINS}, "must differ"),
        ({"log_analytics_workspace_id": "law-shared"}, "workspace resource id"),
    ],
)
def test_bad_values_are_refused(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(env_settings.SettingsError, match=message):
        _settings(**changes)


class FakeAz:
    def __init__(self, **overrides: Any) -> None:
        self.answers: dict[str, Any] = {
            "account show": {"id": SUB, "tenantId": TENANT},
            f"ad group show --group {ADMINS}": {"displayName": "sg-connect-dev-platform-admins"},
            f"ad group show --group {PG}": {"displayName": "sg-connect-dev-postgres-admins"},
            "ad signed-in-user show": {"id": ME},
            "ad group member check": {"value": True},
            "identity show": {"principalId": BUILD},
        }
        self.answers.update(overrides)
        self.calls: list[list[str]] = []

    def __call__(self, arguments: list[str]) -> object:
        self.calls.append(arguments)
        joined = " ".join(arguments)
        for key, value in self.answers.items():
            if joined.startswith(key):
                if isinstance(value, Exception):
                    raise value
                return value
        raise AssertionError(joined)


def test_everything_matching_azure_passes() -> None:
    az = FakeAz()
    assert env_settings.verify(_settings(), az) == []
    # Only reads.
    assert all(call[-1] != "create" and "delete" not in call for call in az.calls)


def test_mismatches_are_reported() -> None:
    az = FakeAz(
        **{
            "account show": {"id": "99999999-9999-4999-8999-999999999999", "tenantId": TENANT},
            f"ad group show --group {PG}": {"displayName": "someone-elses-group"},
            "ad group member check": {"value": False},
            "identity show": env_settings.SettingsError("not found"),
        }
    )
    problems = env_settings.verify(_settings(), az)
    assert len(problems) == 4
    assert "another subscription" in problems[0]
    assert "someone-elses-group" in problems[1]
    assert "not in sg-connect-dev-platform-admins" in problems[2]
    assert "id-connect-build" in problems[3]


def test_the_written_file_is_git_ignored() -> None:
    target = env_settings.target("dev")
    assert target.name == "ids.local.tfvars"
    ignored = subprocess.run(["git", "check-ignore", "-q", str(target)], cwd=ROOT, check=False)
    assert ignored.returncode == 0
