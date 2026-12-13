"""The developer factory's verify gate: runs the AGENTS.md checks for the areas a change touches.

Levels:

    --hook   Stop hook. Reads the hook event on stdin. Quick checks on changed Python files
             (ruff, format, pyright, import contracts). Exit 2 blocks "done" until they pass.
             Skips when nothing changed, or when the same files already passed.
    --quick  The same quick checks, run by hand.
    (none)   Full gate for this branch plus uncommitted work vs the base branch: static checks,
             pytest, migration checks, OpenAPI drift, the UI gate, then the merge lane.

Database tests need CONNECT_TEST_DATABASE_URL (see scripts/setup/test-db.ps1). Without it they
skip, and this script says so: CI still runs them, so never call skipped tests "passed".
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lanes import ROOT, changed_files, classify, default_base, load_policy

UV = ["uv", "run", "--frozen"]
STAMP = ROOT / ".git" / "factory-verify.ok"


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    command: list[str]


@dataclass(frozen=True, slots=True)
class Outcome:
    check: Check
    ok: bool
    output: str


def run(check: Check, stream: bool) -> Outcome:
    if stream:
        print(f"\n==> {check.name}", flush=True)
    done = subprocess.run(
        check.command,
        cwd=ROOT,
        capture_output=not stream,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    output = "" if stream else (done.stdout or "") + (done.stderr or "")
    return Outcome(check, done.returncode == 0, output)


def uncommitted_paths() -> list[str]:
    def lines(*args: str) -> list[str]:
        done = subprocess.run(
            ["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=False
        )
        return [ln for ln in done.stdout.splitlines() if ln.strip()]

    paths = set(lines("diff", "--name-only", "--diff-filter=ACMR", "HEAD"))
    paths.update(lines("ls-files", "--others", "--exclude-standard"))
    return sorted(p for p in paths if (ROOT / p).is_file())


def python_files(paths: Sequence[str]) -> list[str]:
    return [p for p in paths if p.endswith(".py") and p.startswith(("backend/", "scripts/"))]


def quick_checks(py: Sequence[str]) -> list[Check]:
    checks = [
        Check("Ruff", [*UV, "ruff", "check", *py]),
        Check("Ruff format", [*UV, "ruff", "format", "--check", *py]),
        Check("Pyright (changed files)", [*UV, "pyright", *py]),
    ]
    if any(p.startswith("backend/src/") for p in py):
        checks.append(Check("Import contracts", [*UV, "lint-imports"]))
    return checks


def fingerprint(paths: Sequence[str]) -> str:
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.encode())
        digest.update((ROOT / path).read_bytes())
    return digest.hexdigest()


def hook(event: dict[str, Any] | None) -> int:
    if event and event.get("stop_hook_active"):
        return 0  # Already continuing because of this hook: never block twice in a row.
    py = python_files(uncommitted_paths())
    if not py:
        return 0
    stamp = fingerprint(py)
    if STAMP.exists() and STAMP.read_text(encoding="utf-8").strip() == stamp:
        return 0
    failed = [o for o in (run(c, stream=False) for c in quick_checks(py)) if not o.ok]
    if not failed:
        STAMP.write_text(stamp, encoding="utf-8")
        return 0
    report = ["Verify gate failed on your uncommitted Python changes. Fix these before finishing:"]
    for outcome in failed:
        tail = "\n".join(outcome.output.strip().splitlines()[-40:])
        report.append(f"\n--- {outcome.check.name} ---\n{tail}")
    report.append("\nIf a failure is not from this change, tell the user instead of hiding it.")
    print("\n".join(report), file=sys.stderr)
    return 2


def powershell() -> list[str] | None:
    for exe in ("pwsh", "powershell"):
        if shutil.which(exe):
            return [exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
    return None


def bash() -> str | None:
    """A real bash. On Windows prefer Git Bash: System32 bash.exe is the WSL launcher."""
    git = shutil.which("git")
    if git and sys.platform == "win32":
        for candidate in (
            Path(git).parents[1] / "bin" / "bash.exe",
            Path(git).parents[1] / "usr" / "bin" / "bash.exe",
        ):
            if candidate.exists():
                return str(candidate)
    found = shutil.which("bash")
    if found and "system32" in found.lower():
        return None
    return found


def full_checks(paths: Sequence[str], migration_db: bool) -> tuple[list[Check], list[str]]:
    notes: list[str] = []
    checks: list[Check] = []
    touched_py = any(p.endswith(".py") or p in ("pyproject.toml", "uv.lock") for p in paths)
    touched_db = any(p.startswith("database/") for p in paths)
    touched_backend = any(p.startswith(("backend/", "database/", "contracts/")) for p in paths)
    touched_ui = any(p.startswith("ui/") or p in ("package.json", "pnpm-lock.yaml") for p in paths)

    if touched_py or touched_backend:
        checks += [
            Check("Ruff", [*UV, "ruff", "check", "backend", "scripts"]),
            Check("Ruff format", [*UV, "ruff", "format", "--check", "backend", "scripts"]),
            Check("Pyright", [*UV, "pyright"]),
            Check("Import contracts", [*UV, "lint-imports"]),
            Check("Pytest (not migration)", [*UV, "pytest", "-m", "not migration", "-q"]),
        ]
        if not os.environ.get("CONNECT_TEST_DATABASE_URL"):
            notes.append(
                "CONNECT_TEST_DATABASE_URL is not set: database tests were SKIPPED, not passed. "
                "Start one with scripts/setup/test-db.ps1, or rely on CI and say so."
            )
        checks += [
            Check("OpenAPI export", [*UV, "python", "scripts/build/export_openapi.py"]),
            Check("OpenAPI drift", ["git", "diff", "--exit-code", "--", "contracts/openapi.json"]),
        ]
    if touched_db:
        sh = bash()
        if sh:
            checks.append(
                Check(
                    "Released migrations unchanged",
                    [sh, "scripts/compliance/check-migrations-immutable.sh"],
                )
            )
        else:
            notes.append("No bash found: run scripts/compliance/check-migrations-immutable.sh.")
        if migration_db:
            checks.append(Check("Migration tests", [*UV, "pytest", "-m", "migration", "-q"]))
        else:
            notes.append("Migration tests need CONNECT_TEST_DATABASE_URL: SKIPPED.")
    if touched_ui:
        ps = powershell()
        if ps:
            checks.append(Check("UI gate (tools/verify-ui.ps1)", [*ps, "tools/verify-ui.ps1"]))
        else:
            notes.append("No PowerShell found: run tools/verify-ui.ps1 yourself.")
    return checks, notes


def full(base: str) -> int:
    changes = changed_files(base, committed_only=False)
    paths = [p for _, p in changes if (ROOT / p).exists()]
    if not paths:
        print(f"No changes vs {base}. Nothing to verify.")
        return 0
    checks, notes = full_checks(paths, bool(os.environ.get("CONNECT_TEST_DATABASE_URL")))
    outcomes = [run(c, stream=True) for c in checks]

    print("\n================ Verify summary ================")
    for outcome in outcomes:
        print(f"  {'PASS' if outcome.ok else 'FAIL'}  {outcome.check.name}")
    for note in notes:
        print(f"  NOTE  {note}")
    result = classify(changes, load_policy())
    print(f"\n  Lane: {result.lane.upper()} (scripts/factory/lanes.py for details)")
    if result.protected:
        print(f"  Protected paths changed: {', '.join(result.protected)}")
    failed = [o for o in outcomes if not o.ok]
    if failed:
        print(f"\nVERIFY FAILED: {len(failed)} check(s).")
        return 1
    print("\nVERIFY PASSED (see notes for anything skipped).")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").strip().split("\n", 1)[0])
    level = parser.add_mutually_exclusive_group()
    level.add_argument("--hook", action="store_true")
    level.add_argument("--quick", action="store_true")
    parser.add_argument("--base", default=default_base())
    args = parser.parse_args(argv)

    if args.hook:
        raw = sys.stdin.read() if not sys.stdin.isatty() else ""
        try:
            event: dict[str, Any] | None = json.loads(raw) if raw.strip() else None
        except json.JSONDecodeError:
            event = None
        return hook(event)
    if args.quick:
        STAMP.unlink(missing_ok=True)
        code = hook(None)
        print("Quick checks passed." if code == 0 else "Quick checks failed (details above).")
        return 0 if code == 0 else 1
    return full(args.base)


if __name__ == "__main__":
    sys.exit(main())
