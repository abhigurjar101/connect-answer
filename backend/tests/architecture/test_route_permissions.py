"""Every client route of an organization declares the permission it needs.

Blueprint capability matrix: route and action gates are generated from the
`x-required-permission` extension in the OpenAPI contract; AGENTS.md: permissions everywhere.
A route under `/api/v1/tenants/{tenant_id}/` with no permission is open to every signed-in
member of the organization, so a new route must either name a permission from the catalog or
be added, on purpose, to the allow-list below. The allow-list holds exact "METHOD path"
strings (no prefixes) so a new route can never slip in silently, and a stale entry fails.
"""

from __future__ import annotations

import json

from connect.platform.security.catalog import FUNCTIONALITIES
from testsupport import ROOT

_PREFIX = "/api/v1/tenants/{tenant_id}/"
_METHODS = ("get", "post", "put", "patch", "delete")

# Open to any signed-in member on purpose.
_OPEN_TO_MEMBERS = frozenset(
    {
        # A person's own notifications.
        "GET /api/v1/tenants/{tenant_id}/notifications",
        "POST /api/v1/tenants/{tenant_id}/notifications/read",
        "DELETE /api/v1/tenants/{tenant_id}/notifications/{notification_id}",
        # Shared public code sets (ICD-10, HCPCS) and the reference lists, views and records
        # served beside them.
        "GET /api/v1/tenants/{tenant_id}/reference/icd",
        "GET /api/v1/tenants/{tenant_id}/reference/codes/hcpcs",
        "GET /api/v1/tenants/{tenant_id}/reference/codes/icd",
        "GET /api/v1/tenants/{tenant_id}/reference/lists",
        "GET /api/v1/tenants/{tenant_id}/reference/views/{name}",
        "GET /api/v1/tenants/{tenant_id}/reference/lists/{owner}/{key}",
        "GET /api/v1/tenants/{tenant_id}/reference/records",
        "GET /api/v1/tenants/{tenant_id}/reference/records/{owner}/{key}/mine",
        "POST /api/v1/tenants/{tenant_id}/reference/records/{owner}/{key}/mine",
        "PUT /api/v1/tenants/{tenant_id}/reference/records/{owner}/{key}/mine/{record_id}",
        "GET /api/v1/tenants/{tenant_id}/reference/records/{owner}/{key}",
    }
)


def _operations() -> dict[str, dict[str, object]]:
    paths = json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))["paths"]
    return {
        f"{method.upper()} {path}": op
        for path, item in paths.items()
        if path.startswith(_PREFIX)
        for method, op in item.items()
        if method in _METHODS
    }


def test_every_client_route_declares_a_permission_or_is_allow_listed() -> None:
    missing = sorted(
        name
        for name, op in _operations().items()
        if "x-required-permission" not in op and name not in _OPEN_TO_MEMBERS
    )
    assert not missing, "routes without x-required-permission:\n" + "\n".join(missing)


def test_allow_list_has_no_stale_entries() -> None:
    stale = sorted(_OPEN_TO_MEMBERS - _operations().keys())
    assert not stale, "allow-list entries not in the contract:\n" + "\n".join(stale)


def test_allow_listed_routes_really_declare_no_permission() -> None:
    ops = _operations()
    gated = sorted(n for n in _OPEN_TO_MEMBERS if "x-required-permission" in ops.get(n, {}))
    assert not gated, "allow-listed but now gated (remove from the list):\n" + "\n".join(gated)


def test_permission_codes_are_in_the_catalog() -> None:
    unknown = sorted(
        f"{name}: {op['x-required-permission']}"
        for name, op in _operations().items()
        if "x-required-permission" in op and not _known(op["x-required-permission"])
    )
    assert not unknown, "codes not in FUNCTIONALITIES:\n" + "\n".join(unknown)


def _known(value: object) -> bool:
    # One {"code", "level"} requirement, or a list of them.
    items = value if isinstance(value, list) else [value]
    return all(isinstance(i, dict) and i.get("code") in FUNCTIONALITIES for i in items)
