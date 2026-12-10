"""Scan test files, fixtures, seed data and golden cases for PHI-shaped values and secrets.

Audit rows C0478, C0613, C0652: tests use synthetic data only. This scan looks, in the files
tests and seeds are made of, for values that look real:

- SSNs with a valid area, group and serial (not 000, 666 or 9xx; not 00; not 0000);
- Medicare Beneficiary Identifiers (MBI) in CMS's format;
- card numbers that pass the Luhn check;
- private keys, cloud and vendor API keys and tokens;
- connection strings with a password for a host other than a local or test one;
- email addresses at domains that are not reserved for tests or our own;
- US phone numbers outside the 555 exchange that is set aside for fiction.

A value known to be synthetic (a vendor's published test card, CMS's sample MBI) goes in
`fixture_scan_allowlist.txt` beside this file, with the reason. Run from anywhere:

    python scripts/compliance/scan_fixtures.py

It prints each finding as `path:line: kind: value` and exits 1 when there is any. Standard
library only, so CI runs it without installing anything.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALLOWLIST = Path(__file__).with_name("fixture_scan_allowlist.txt")

# Where test data lives. Globs are relative to the repository root.
INCLUDE = (
    "backend/tests/**/*",
    "backend/src/connect/**/tests/**/*",
    "backend/src/connect/ai/evaluations/**/*",
    "backend/src/connect/modules/intake/domain/golden*.py",
    "backend/src/connect/modules/intake/domain/lcd_seeds.py",
    "backend/src/connect/integrations/**/fake*.py",
    "backend/src/connect/integrations/**/local*.py",
    "database/**/seed_data/**/*",
    "ui/apps/*/src/**/*.test.ts",
    "ui/apps/*/src/**/*.test.tsx",
    "ui/apps/*/src/**/__tests__/**/*",
    "ui/apps/*/src/**/mocks/**/*",
    "ui/apps/*/e2e/**/*",
    "ui/packages/*/src/**/*.test.ts",
    "ui/packages/*/src/**/*.test.tsx",
    "ui/apps/*/tests/**/*",
    "ui/packages/*/tests/**/*",
)
TEXT_SUFFIXES = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".json", ".csv", ".txt", ".sql", ".yml", ".yaml",
    ".xml", ".hl7", ".edi", ".x12", ".md", ".html", ".toml", ".ini", ".env", ".tsv", "",
}  # fmt: skip
SKIP_PARTS = {"node_modules", ".venv", "__pycache__", "dist", ".git", ".pytest_cache"}

# Test-reserved and our own email domains: RFC 2606/6761 names, and the product's domains
# (support and notification addresses, never a patient's).
TEST_DOMAINS = (
    "example.com", "example.org", "example.net", "example.edu", "example", "test", "invalid",
    "localhost", "local", "connectanswer.ai", "connectanswer.com", "connect-answer.com",
)  # fmt: skip
LOCAL_HOSTS = re.compile(
    r"^(localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0|db|postgres|postgresql|redis|host|hostname|"
    r"server|[\w.-]*\.(test|example|invalid|localhost|local)|example\.(com|org|net))$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Finding:
    path: str
    line: int
    kind: str
    value: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.kind}: {self.value}"


# ---- detectors ---------------------------------------------------------------------------

_SSN = re.compile(r"(?<![\w-])(\d{3})-(\d{2})-(\d{4})(?![\w-])")
_MBI_LETTER = "AC-HJKMNP-RT-Y"
_MBI = re.compile(
    rf"(?<![A-Za-z0-9])[1-9][{_MBI_LETTER}][{_MBI_LETTER}0-9][0-9]-?[{_MBI_LETTER}]"
    rf"[{_MBI_LETTER}0-9][0-9]-?[{_MBI_LETTER}]{{2}}[0-9]{{2}}(?![A-Za-z0-9])"
)
_CARD = re.compile(r"(?<![\w.-])(?:\d[ -]?){12,18}\d(?![\w.-])")
_PRIVATE_KEY = re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED |PGP )?PRIVATE KEY")
_KEYS = {
    "AWS access key": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "Anthropic key": re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    "OpenAI key": re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{32,}\b"),
    "GitHub token": re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}\b"),
    "Slack token": re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"),
    "Google API key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    "Stripe live key": re.compile(r"\b(?:sk|rk)_live_[0-9A-Za-z]{16,}"),
    "SendGrid key": re.compile(r"\bSG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}\b"),
    "Azure storage key": re.compile(r"AccountKey=[A-Za-z0-9+/]{80,}={0,2}"),
    "Azure shared access signature": re.compile(r"\bsig=[A-Za-z0-9%+/]{40,}={0,2}"),
    "JSON web token": re.compile(
        r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{20,}"
    ),
}
_URL_PASSWORD = re.compile(
    r"\b(?:postgres(?:ql)?(?:\+\w+)?|mysql|mssql|sqlserver|redis|rediss|amqps?|mongodb(?:\+srv)?)"
    r"://([^:/@\s'\"]+):([^@/\s'\"]+)@([^:/\s'\"?]+)"
)
_ADO_PASSWORD = re.compile(
    r"(?:Server|Data Source|Host)=([^;'\"]+);[^'\"\n]*?(?:Password|Pwd)=([^;'\"\s]+)", re.I
)
# Not after ":" so the password of a connection string (user:pass@host) is not an address.
_EMAIL = re.compile(r"(?<![\w.+:-])[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)\b")
_PHONE = re.compile(
    r"(?<![\w-])(?:\+?1[ .-]?)?\(?([2-9]\d{2})\)?[ .-]?([2-9]\d{2})[ .-]([0-9]{4})(?![\w-])"
)
_PHONE_E164 = re.compile(r"(?<![\w])\+1([2-9]\d{2})([2-9]\d{2})(\d{4})(?!\d)")


def luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def _real_ssn(area: str, group: str, serial: str) -> bool:
    return (
        area not in {"000", "666"}
        and not area.startswith("9")
        and group != "00"
        and (serial != "0000")
    )


def _test_domain(domain: str) -> bool:
    lowered = domain.lower().rstrip(".")
    return any(lowered == d or lowered.endswith("." + d) for d in TEST_DOMAINS)


def _not_a_real_phone(area: str, exchange: str) -> bool:
    """555 is the fiction exchange (555-01xx is the range set aside for it); any 555 number,
    and 555 as an area code, is treated as made up here. N11 codes (211 to 911) are service
    codes, never a person's number."""
    return "555" in (area, exchange) or area[1:] == "11" or exchange[1:] == "11"


def scan_line(text: str) -> Iterator[tuple[str, str]]:
    """(kind, value) for every finding on one line."""
    for match in _SSN.finditer(text):
        if _real_ssn(*match.groups()):
            yield "SSN", match.group(0)
    for match in _MBI.finditer(text):
        yield "Medicare beneficiary id", match.group(0)
    for match in _CARD.finditer(text):
        digits = re.sub(r"\D", "", match.group(0))
        is_card = 13 <= len(digits) <= 19 and digits[0] in "3456" and luhn(digits)
        if is_card and len(set(digits)) > 1:  # one digit repeated is not a card
            yield "card number", match.group(0)
    if _PRIVATE_KEY.search(text):
        yield "private key", "-----BEGIN PRIVATE KEY-----"
    for kind, pattern in _KEYS.items():
        for match in pattern.finditer(text):
            yield kind, match.group(0)[:40]
    for match in _URL_PASSWORD.finditer(text):
        host = match.group(3)
        if not LOCAL_HOSTS.match(host):
            yield "connection string with a password", match.group(0)
    for match in _ADO_PASSWORD.finditer(text):
        host = match.group(1).split(",")[0].strip()
        if not LOCAL_HOSTS.match(host.replace("tcp:", "")):
            yield "connection string with a password", match.group(0)[:80]
    for match in _EMAIL.finditer(text):
        if not _test_domain(match.group(1)):
            yield "email at a real domain", match.group(0)
    for pattern in (_PHONE, _PHONE_E164):
        for match in pattern.finditer(text):
            area, exchange, _ = match.groups()
            if not _not_a_real_phone(area, exchange):
                yield "phone outside 555", match.group(0).strip()


# ---- files and the allowlist -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Allowed:
    values: frozenset[str]
    """Exact values known to be synthetic or public."""
    patterns: tuple[re.Pattern[str], ...]
    """Regular expressions a value may match in full."""
    paths: tuple[str, ...]
    """Globs of files not scanned at all."""


def load_allowlist(path: Path = ALLOWLIST) -> Allowed:
    """Lines: `value: <text>`, `regex: <pattern>` or `path: <glob>`, each followed by
    `  # <reason>`. A line without a reason is refused."""
    values: set[str] = set()
    patterns: list[re.Pattern[str]] = []
    paths: list[str] = []
    if not path.is_file():
        return Allowed(frozenset(), (), ())
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        entry, _, reason = line.partition("  # ")
        if not reason.strip():
            raise SystemExit(f"{path.name}:{number}: give the reason after '  # '")
        kind, _, text = entry.partition(":")
        text = text.strip()
        if kind == "value":
            values.add(text)
        elif kind == "regex":
            patterns.append(re.compile(text))
        elif kind == "path":
            paths.append(text)
        else:
            raise SystemExit(f"{path.name}:{number}: start with value:, regex: or path:")
    return Allowed(frozenset(values), tuple(patterns), tuple(paths))


def files(root: Path = ROOT, include: Sequence[str] = INCLUDE) -> list[Path]:
    found: set[Path] = set()
    for pattern in include:
        for path in root.glob(pattern):
            if not path.is_file() or SKIP_PARTS & set(path.relative_to(root).parts):
                continue
            if path.suffix.lower() in TEXT_SUFFIXES and path.stat().st_size < 5_000_000:
                found.add(path)
    return sorted(found)


def scan(root: Path = ROOT, allowed: Allowed | None = None) -> list[Finding]:
    allow = allowed if allowed is not None else load_allowlist()
    findings: list[Finding] = []
    for path in files(root):
        relative = path.relative_to(root).as_posix()
        if any(fnmatch(relative, glob) for glob in allow.paths):
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        for number, text in enumerate(lines, start=1):
            for kind, value in scan_line(text):
                if value in allow.values or any(p.fullmatch(value) for p in allow.patterns):
                    continue
                findings.append(Finding(relative, number, kind, value))
    return findings


def main() -> int:
    findings = scan()
    for finding in findings:
        print(finding)
    scanned = len(files())
    if findings:
        print(
            f"\n{len(findings)} finding(s) in {scanned} test and fixture files. Replace them with"
            " synthetic values, or add a known synthetic value to"
            f" {ALLOWLIST.relative_to(ROOT).as_posix()} with the reason."
        )
        return 1
    print(
        f"Fixture scan passed: {scanned} test and fixture files, no PHI-shaped values or secrets."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
