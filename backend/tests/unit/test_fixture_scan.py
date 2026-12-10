"""The fixture scan (scripts/compliance/scan_fixtures.py, audit rows C0478, C0613, C0652):
it finds PHI-shaped values and secrets, and the repository's tests, fixtures, seeds and
golden cases hold none outside the reviewed allowlist. CI runs the script too
(.azuredevops/pipelines/security.yml)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

from testsupport import ROOT

SCRIPT = ROOT / "scripts" / "compliance" / "scan_fixtures.py"


def _scanner() -> ModuleType:
    spec = importlib.util.spec_from_file_location("scan_fixtures", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["scan_fixtures"] = module
    spec.loader.exec_module(module)
    return module


def _kinds(line: str) -> set[str]:
    return {kind for kind, _ in _scanner().scan_line(line)}


def test_it_finds_phi_shaped_values() -> None:
    assert _kinds("ssn 219-09-9999") == {"SSN"}
    assert _kinds("ssn 000-12-3456 or 666-12-3456 or 912-12-3456") == set()
    assert _kinds("mbi 2AC3-DE4-FG56") == {"Medicare beneficiary id"}
    assert _kinds("card 4111 1111 1111 1111") == {"card number"}
    assert _kinds("card 4111 1111 1111 1112") == set()  # fails the Luhn check
    assert _kinds("reach me at jane.doe@hotmail.com") == {"email at a real domain"}
    assert _kinds("reach me at jane@clinic.example.com or a@b.test") == set()
    assert _kinds("call (212) 867-5309") == {"phone outside 555"}
    assert _kinds("call (212) 555-0142 or +12125550142 or (911) 629-7311") == set()


def test_it_finds_secrets() -> None:
    assert _kinds("-----BEGIN RSA PRIVATE KEY-----") == {"private key"}
    assert _kinds("key = 'AKIAABCDEFGHIJKLMNOP'") == {"AWS access key"}
    assert _kinds("token ghp_" + "a" * 36) == {"GitHub token"}
    assert _kinds("postgresql://app:hunter2@prod-db.postgres.database.azure.com/connect") == {
        "connection string with a password"
    }
    assert _kinds("postgresql+psycopg://connect:connect@127.0.0.1:5544/connect") == set()


def test_the_allowlist_needs_a_reason(tmp_path: Path) -> None:
    scanner = _scanner()
    good = tmp_path / "good.txt"
    good.write_text("value: 123-45-6789  # a placeholder\n", encoding="utf-8")
    assert "123-45-6789" in scanner.load_allowlist(good).values
    bad = tmp_path / "bad.txt"
    bad.write_text("value: 219-09-9999\n", encoding="utf-8")
    try:
        scanner.load_allowlist(bad)
    except SystemExit:
        pass
    else:
        raise AssertionError("an entry without a reason was accepted")


def test_no_test_fixture_seed_or_golden_case_holds_phi_or_secrets() -> None:
    scanner = _scanner()
    findings = scanner.scan()
    assert [str(f) for f in findings] == []
    assert len(scanner.files()) > 500  # the scan really looked at the tests and fixtures
