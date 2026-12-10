"""No patient data to advertising platforms (audit row C0530).

Leads come in from Meta lead forms and Google Sheets; nothing goes back. No module sends
an outcome, a conversion or a lead's details to an ad platform (Meta Conversions API, Google
Ads offline conversions, TikTok, LinkedIn, pixels and tags). This test reads the backend
source, the UI apps and packages, and the dependency lists, and checks the acquisition
ports: a lead feed only fetches.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from testsupport import ROOT

BACKEND = ROOT / "backend" / "src" / "connect"
UI = ROOT / "ui"
ACQUISITION = BACKEND / "modules" / "acquisition"

# Outbound ad-platform endpoints, SDKs and tags. Lowercase text is searched.
AD_PATTERNS = {
    "Meta Graph API (Conversions API, custom audiences)": r"graph\.facebook\.com",
    "Meta pixel": r"connect\.facebook\.net|\bfbq\(",
    "Meta business SDK": r"facebook[_-]business|facebook_business",
    "Conversions API": r"conversions[ _-]?api|conversion[ -]api|/events\?access_token",
    "Google Ads": r"googleads\.googleapis|google[._-]ads|googleadservices|adwords",
    "Google tags": r"googletagmanager|\bgtag\(|doubleclick",
    "TikTok": r"business-api\.tiktok|analytics\.tiktok|tiktok[_-]business",
    "LinkedIn ads": r"api\.linkedin\.com/rest/conversion|snap\.licdn",
    "Offline conversion upload": r"offline[_ -]?conversion|upload[_ ]?click[_ ]?conversion",
}

# Reviewed exceptions: (relative path, pattern label, why). Empty: nothing sends.
ALLOWED: set[tuple[str, str]] = set()

AD_PACKAGES = re.compile(
    r"facebook[-_]business|google[-_]ads|googleads|tiktok|linkedin[-_]api|react-facebook-pixel"
    r"|@types/gtag|react-ga|ga-4-react"
)


def _files() -> list[Path]:
    found = [p for p in BACKEND.rglob("*.py") if "tests" not in p.parts]
    for app in ("apps", "packages"):
        base = UI / app
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            if "node_modules" in path.parts or "dist" in path.parts or not path.is_file():
                continue
            if path.suffix in {".ts", ".tsx", ".js", ".jsx", ".html", ".json"}:
                if path.name.endswith((".test.ts", ".test.tsx")) or path.name == "openapi.json":
                    continue
                found.append(path)
    return found


def test_no_code_calls_an_ad_platform() -> None:
    offenders: list[str] = []
    for path in _files():
        text = path.read_text(encoding="utf-8", errors="ignore").lower()
        relative = path.relative_to(ROOT).as_posix()
        for label, pattern in AD_PATTERNS.items():
            if re.search(pattern, text) and (relative, label) not in ALLOWED:
                offenders.append(f"{relative}: {label}")
    assert offenders == []


def test_no_ad_platform_package_is_a_dependency() -> None:
    names: list[str] = []
    for pyproject in [ROOT / "pyproject.toml", *ROOT.glob("backend/**/pyproject.toml")]:
        if pyproject.is_file():
            names.extend(re.findall(r'"([A-Za-z0-9_.\-]+)', pyproject.read_text(encoding="utf-8")))
    for package in UI.glob("**/package.json"):
        if "node_modules" in package.parts:
            continue
        data = json.loads(package.read_text(encoding="utf-8"))
        for key in ("dependencies", "devDependencies", "peerDependencies"):
            names.extend(data.get(key, {}))
    assert [n for n in names if AD_PACKAGES.search(n.lower())] == []


def _class(tree: ast.Module, name: str) -> ast.ClassDef:
    return next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == name)


def _methods(node: ast.ClassDef) -> set[str]:
    return {
        n.name
        for n in node.body
        if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef) and not n.name.startswith("_")
    }


def test_lead_feeds_only_read_leads_in() -> None:
    ports = ast.parse((ACQUISITION / "application" / "ports.py").read_text(encoding="utf-8"))
    assert _methods(_class(ports, "LeadFeed")) == {"kind", "fetch"}
    outside = ast.parse((ACQUISITION / "infrastructure" / "outside.py").read_text(encoding="utf-8"))
    for feed in ("MetaLeadForms", "GoogleSheetsFeed"):
        assert _methods(_class(outside, feed)) == {"fetch"}, feed


def test_no_acquisition_port_reports_outcomes_outward() -> None:
    """No port, class or method in acquisition is shaped like an outcome or conversion
    report (Attribution in domain/leads.py keeps labels only, never sends them)."""
    outward = re.compile(
        r"(upload|send|post|report)_conversion|conversions?_api|report_outcome|send_outcome|post_outcome|audience|pixel"
    )
    offenders: list[str] = []
    for path in ACQUISITION.rglob("*.py"):
        if "tests" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            named = isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
            if named and outward.search(node.name.lower()):  # pyright: ignore[reportAttributeAccessIssue]
                offenders.append(f"{path.name}: {node.name}")  # pyright: ignore[reportAttributeAccessIssue]
    assert offenders == []
    leads = ast.parse((ACQUISITION / "domain" / "leads.py").read_text(encoding="utf-8"))
    attribution = _class(leads, "Attribution")
    assert _methods(attribution) == set()
