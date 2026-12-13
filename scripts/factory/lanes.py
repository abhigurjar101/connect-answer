"""Works out a change's merge lane (green, amber, red) from the files it touches.

The rules live in `.ai/factory/lanes.toml`. A change takes the strictest lane of any file; a file
that matches no rule is amber.
Policy: AIDocs/13-Agentic-Software-Factory/connect-answer-ai-factory.md.

Usage (from the repository root):

    uv run python scripts/factory/lanes.py           # branch + uncommitted vs origin/main
    uv run python scripts/factory/lanes.py --base origin/main --committed-only
    uv run python scripts/factory/lanes.py --azure         # PR pipeline: build tag and summary
    uv run python scripts/factory/lanes.py --json
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
POLICY_FILE = ROOT / ".ai" / "factory" / "lanes.toml"
ORDER = {"green": 0, "amber": 1, "red": 2}


@dataclass(frozen=True, slots=True)
class Policy:
    red: tuple[str, ...]
    amber: tuple[str, ...]
    green: tuple[str, ...]
    protected: tuple[str, ...]
    new_module_roots: tuple[str, ...]


@dataclass(slots=True)
class Result:
    lane: str = "green"
    files: dict[str, str] = field(default_factory=dict[str, str])
    reasons: dict[str, str] = field(default_factory=dict[str, str])
    protected: list[str] = field(default_factory=list[str])

    def raise_to(self, path: str, lane: str, reason: str) -> None:
        self.files[path] = lane
        self.reasons[path] = reason
        if ORDER[lane] > ORDER[self.lane]:
            self.lane = lane


def load_policy(path: Path = POLICY_FILE) -> Policy:
    data: dict[str, Any] = tomllib.loads(path.read_text(encoding="utf-8"))

    def paths(section: str) -> tuple[str, ...]:
        return tuple(str(p) for p in data.get(section, {}).get("paths", []))

    return Policy(
        red=paths("red"),
        amber=paths("amber"),
        green=paths("green"),
        protected=paths("protected"),
        new_module_roots=tuple(str(p) for p in data.get("amber", {}).get("new_module_roots", [])),
    )


def matches(path: str, patterns: tuple[str, ...]) -> str | None:
    """The first pattern that matches the repo-relative POSIX path, if any."""
    pure = PurePosixPath(path)
    for pattern in patterns:
        if pure.full_match(pattern):
            return pattern
    return None


def classify(
    changes: list[tuple[str, str]],
    policy: Policy,
    exists_on_base: Any = None,
) -> Result:
    """Classify `(status, path)` pairs. `status` is a git letter (A, M, D, R...).

    `exists_on_base(path) -> bool` tells whether a folder exists on the base branch; it is
    used to spot a new module. Without it, new modules are not detected.
    """
    result = Result()
    for status, path in changes:
        if hit := matches(path, policy.protected):
            result.protected.append(path)
        if hit := matches(path, policy.red):
            result.raise_to(path, "red", f"red: {hit}")
            continue
        new_module = _new_module(path, status, policy, exists_on_base)
        if new_module:
            result.raise_to(path, "amber", f"amber: new module {new_module}")
            continue
        if hit := matches(path, policy.amber):
            result.raise_to(path, "amber", f"amber: {hit}")
            continue
        if hit := matches(path, policy.green):
            result.raise_to(path, "green", f"green: {hit}")
            continue
        result.raise_to(path, "amber", "amber: no rule matched (default)")
    return result


def _new_module(path: str, status: str, policy: Policy, exists_on_base: Any) -> str | None:
    if exists_on_base is None or not status.startswith("A"):
        return None
    for root in policy.new_module_roots:
        prefix = root.rstrip("/") + "/"
        if not path.startswith(prefix):
            continue
        rest = path[len(prefix) :].split("/")
        if len(rest) < 2:
            return None
        folder = prefix + rest[0]
        if not exists_on_base(folder):
            return folder
    return None


def _git(*args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=False
    )
    if done.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout


def _name_status(output: str) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for line in output.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        status = parts[0]
        # Renames and copies list old and new paths; both count.
        pairs.extend((status, p) for p in parts[1:])
    return pairs


def changed_files(base: str, committed_only: bool) -> list[tuple[str, str]]:
    pairs = _name_status(_git("diff", "--name-status", f"{base}...HEAD"))
    if not committed_only:
        pairs += _name_status(_git("diff", "--name-status", "HEAD"))
        untracked = _git("ls-files", "--others", "--exclude-standard").splitlines()
        pairs += [("A", p) for p in untracked if p.strip()]
    seen: dict[str, str] = {}
    for status, path in pairs:
        seen.setdefault(path, status)
    return sorted((s, p) for p, s in seen.items())


def default_base() -> str:
    target = os.environ.get("SYSTEM_PULLREQUEST_TARGETBRANCH", "")
    if target.startswith("refs/heads/"):
        return "origin/" + target.removeprefix("refs/heads/")
    return "origin/main"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").strip().split("\n", 1)[0])
    parser.add_argument("--base", default=default_base())
    parser.add_argument("--committed-only", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--azure", action="store_true", help="emit Azure Pipelines commands")
    args = parser.parse_args(argv)

    base: str = args.base
    policy = load_policy()
    changes = changed_files(base, committed_only=args.committed_only or args.azure)

    def exists_on_base(folder: str) -> bool:
        probe = subprocess.run(
            ["git", "cat-file", "-e", f"{base}:{folder}"],
            cwd=ROOT,
            capture_output=True,
            check=False,
        )
        return probe.returncode == 0

    result = classify(changes, policy, exists_on_base)
    if not changes:
        result.lane = "green"

    if args.json:
        print(
            json.dumps(
                {"lane": result.lane, "files": result.reasons, "protected": result.protected},
                indent=2,
            )
        )
        return 0

    print(f"Lane: {result.lane.upper()}  ({len(changes)} file(s) vs {base})")
    for lane in ("red", "amber", "green"):
        hits = [p for p, ln in result.files.items() if ln == lane]
        if hits:
            print(f"\n{lane}:")
            for path in hits:
                print(f"  {path}  [{result.reasons[path]}]")
    if result.protected:
        print("\nProtected paths changed (the test-author or a person owns these):")
        for path in result.protected:
            print(f"  {path}")

    if args.azure:
        print(f"##vso[build.addbuildtag]lane-{result.lane}")
        if result.lane != "green":
            print(
                f"##vso[task.logissue type=warning]Lane {result.lane.upper()}: "
                "a person approves this pull request."
            )
        if result.protected:
            print(
                "##vso[task.logissue type=warning]Protected tests or gates changed: "
                + ", ".join(result.protected)
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
