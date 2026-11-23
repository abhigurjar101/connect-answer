"""Write an environment's ids to `infrastructure/environments/<env>/ids.local.tfvars`.

The values come from the Azure owner's reply to the access request
(AIDocs/09-Deployment/Runbooks/azure-dev-access-request.md, part E). None is a secret, but
subscription and tenant ids stay out of git, so they go in this git-ignored file instead
of terraform.tfvars.

    uv run python scripts/infra/env_settings.py dev \
        --subscription-id <guid> --tenant-id <guid> \
        --platform-admins-group <guid> --postgres-admins-group <guid> \
        --build-principal <guid> \
        --budget-email ops@example.com --budget-email finance@example.com \
        [--budget 400] [--log-analytics-workspace-id <resource id>] [--no-verify]

Before writing, it checks the values against Azure with read-only `az` calls (you must be
signed in with `az login`): the subscription and tenant you are signed in to, that each
group has the name the request asked for, that you are in the platform admins group, and
that the build principal is the `id-connect-build` identity. `--no-verify` skips that.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENVIRONMENTS = ("dev", "stage", "prod")
GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
WORKSPACE = re.compile(
    r"^/subscriptions/[0-9a-f-]{36}/resourcegroups/[^/]+/providers/"
    r"microsoft\.operationalinsights/workspaces/[^/]+$",
    re.IGNORECASE,
)
ZERO = "00000000-0000-0000-0000-000000000000"


class SettingsError(ValueError):
    pass


@dataclass(frozen=True)
class Settings:
    environment: str
    subscription_id: str
    tenant_id: str
    platform_admins_group: str
    postgres_admins_group: str
    build_principal: str
    budget_emails: tuple[str, ...]
    budget: int = 400
    log_analytics_workspace_id: str = ""

    @property
    def platform_admins_name(self) -> str:
        return f"sg-connect-{self.environment}-platform-admins"

    @property
    def postgres_admins_name(self) -> str:
        return f"sg-connect-{self.environment}-postgres-admins"


def _guid(name: str, value: str) -> str:
    cleaned = value.strip().lower()
    if not GUID.match(cleaned) or cleaned == ZERO:
        raise SettingsError(f"{name} must be a GUID, got {value!r}")
    return cleaned


def parse(
    environment: str,
    *,
    subscription_id: str,
    tenant_id: str,
    platform_admins_group: str,
    postgres_admins_group: str,
    build_principal: str,
    budget_emails: Sequence[str],
    budget: int = 400,
    log_analytics_workspace_id: str = "",
) -> Settings:
    """Check every value's shape. Raises SettingsError naming the first bad one."""
    if environment not in ENVIRONMENTS:
        raise SettingsError(f"environment must be one of {', '.join(ENVIRONMENTS)}")
    emails = tuple(dict.fromkeys(item.strip().lower() for item in budget_emails if item.strip()))
    if not emails:
        raise SettingsError("give at least one --budget-email")
    for email in emails:
        if not EMAIL.match(email):
            raise SettingsError(f"not an email address: {email!r}")
    if budget <= 0:
        raise SettingsError("budget must be a positive number of US dollars")
    workspace = log_analytics_workspace_id.strip()
    if workspace and not WORKSPACE.match(workspace):
        raise SettingsError("log analytics workspace id must be a full workspace resource id")
    settings = Settings(
        environment=environment,
        subscription_id=_guid("subscription id", subscription_id),
        tenant_id=_guid("tenant id", tenant_id),
        platform_admins_group=_guid("platform admins group", platform_admins_group),
        postgres_admins_group=_guid("postgres admins group", postgres_admins_group),
        build_principal=_guid("build principal", build_principal),
        budget_emails=emails,
        budget=budget,
        log_analytics_workspace_id=workspace,
    )
    if settings.platform_admins_group == settings.postgres_admins_group:
        raise SettingsError("the platform admins and postgres admins groups must differ")
    return settings


def _list(values: Sequence[str]) -> str:
    return "[" + ", ".join(json.dumps(item) for item in values) + "]"


def render(settings: Settings) -> str:
    """The tfvars body. Later -var-file arguments override terraform.tfvars."""
    lines = [
        f"# {settings.environment}: ids from the Azure owner's reply. Written by",
        "# scripts/infra/env_settings.py. Git-ignored: do not commit.",
        "",
        f"subscription_id = {json.dumps(settings.subscription_id)}",
        f"tenant_id       = {json.dumps(settings.tenant_id)}",
        "",
        f"# {settings.platform_admins_name}: AKS cluster admin and Key Vault secrets officer.",
        f"aks_admin_group_object_ids    = {_list([settings.platform_admins_group])}",
        f"secrets_officer_principal_ids = {_list([settings.platform_admins_group])}",
        "",
        f"postgres_entra_admin_object_id      = {json.dumps(settings.postgres_admins_group)}",
        f"postgres_entra_admin_principal_name = {json.dumps(settings.postgres_admins_name)}",
        "",
        "# id-connect-build, the sc-connect-build service connection: pushes images.",
        f"acr_push_principal_ids = {_list([settings.build_principal])}",
        "",
        f"budget_amount         = {settings.budget}",
        f"budget_contact_emails = {_list(settings.budget_emails)}",
    ]
    if settings.log_analytics_workspace_id:
        lines += [
            "",
            "# Reuse the existing workspace (ADR-004 §6 rule 3).",
            "log_analytics_create      = false",
            f"log_analytics_existing_id = {json.dumps(settings.log_analytics_workspace_id)}",
        ]
    return "\n".join(lines) + "\n"


Az = Callable[[list[str]], object]


def run_az(arguments: list[str]) -> object:
    """One read-only `az` call, as JSON."""
    # A terminal opened before the Azure CLI was installed does not have it on PATH yet.
    installed = Path(r"C:\Program Files\Microsoft SDKs\Azure\CLI2\wbin\az.cmd")
    executable = (
        shutil.which("az")
        or shutil.which("az.cmd")
        or (str(installed) if installed.exists() else None)
    )
    if executable is None:
        raise SettingsError("the Azure CLI (az) is not installed")
    done = subprocess.run(
        [executable, *arguments, "--output", "json"],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        message = done.stderr.strip().splitlines()[-1:] or ["az failed"]
        raise SettingsError(f"az {' '.join(arguments[:3])}: {message[0]}")
    return json.loads(done.stdout or "null")


def verify(settings: Settings, az: Az = run_az) -> list[str]:
    """What does not match Azure, as plain sentences. Empty when everything matches."""
    problems: list[str] = []
    account = az(["account", "show"])
    if not isinstance(account, dict):
        return ["could not read the signed-in account; run az login"]
    if str(account.get("id", "")).lower() != settings.subscription_id:
        problems.append(
            "you are signed in to another subscription; run "
            f"az account set --subscription {settings.subscription_id}"
        )
    if str(account.get("tenantId", "")).lower() != settings.tenant_id:
        problems.append("the tenant id does not match the signed-in directory")

    for group_id, expected in (
        (settings.platform_admins_group, settings.platform_admins_name),
        (settings.postgres_admins_group, settings.postgres_admins_name),
    ):
        try:
            group = az(["ad", "group", "show", "--group", group_id])
        except SettingsError:
            problems.append(f"group {group_id} was not found (expected {expected})")
            continue
        name = group.get("displayName") if isinstance(group, dict) else None
        if name != expected:
            problems.append(f"group {group_id} is {name!r}, expected {expected!r}")

    me = az(["ad", "signed-in-user", "show"])
    my_id = me.get("id") if isinstance(me, dict) else None
    if my_id:
        member = az(
            [
                "ad",
                "group",
                "member",
                "check",
                "--group",
                settings.platform_admins_group,
                "--member-id",
                str(my_id),
            ]
        )
        if not (isinstance(member, dict) and member.get("value")):
            problems.append(
                f"you are not in {settings.platform_admins_name}; ask the Entra admin to add "
                "you, then run az login again so your token carries the group"
            )

    try:
        identity = az(
            [
                "identity",
                "show",
                "--name",
                "id-connect-build",
                "--resource-group",
                "rg-connect-shared",
            ]
        )
    except SettingsError:
        problems.append("the id-connect-build identity was not found in rg-connect-shared")
    else:
        principal = identity.get("principalId") if isinstance(identity, dict) else None
        if str(principal or "").lower() != settings.build_principal:
            problems.append("the build principal is not id-connect-build's principalId")
    return problems


def target(environment: str) -> Path:
    return ROOT / "infrastructure" / "environments" / environment / "ids.local.tfvars"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("environment", choices=ENVIRONMENTS)
    parser.add_argument("--subscription-id", required=True)
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--platform-admins-group", required=True)
    parser.add_argument("--postgres-admins-group", required=True)
    parser.add_argument("--build-principal", required=True)
    parser.add_argument("--budget-email", action="append", default=[], dest="budget_emails")
    parser.add_argument("--budget", type=int, default=400)
    parser.add_argument("--log-analytics-workspace-id", default="")
    parser.add_argument("--no-verify", action="store_true", help="skip the read-only az checks")
    arguments = parser.parse_args(argv)
    try:
        settings = parse(
            arguments.environment,
            subscription_id=arguments.subscription_id,
            tenant_id=arguments.tenant_id,
            platform_admins_group=arguments.platform_admins_group,
            postgres_admins_group=arguments.postgres_admins_group,
            build_principal=arguments.build_principal,
            budget_emails=arguments.budget_emails,
            budget=arguments.budget,
            log_analytics_workspace_id=arguments.log_analytics_workspace_id,
        )
        problems = [] if arguments.no_verify else verify(settings)
    except SettingsError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if problems:
        print("Not written. These do not match Azure:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    path = target(settings.environment)
    path.write_text(render(settings), encoding="utf-8", newline="\n")
    print(f"Wrote {path.relative_to(ROOT)} (git-ignored).")
    print(f"Next: powershell -File scripts/infra/plan.ps1 {settings.environment}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
