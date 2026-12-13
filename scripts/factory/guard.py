"""PreToolUse hook for the implementer agent: blocks edits to protected paths.

Protected paths (invariant tests, compliance checks, the factory's own gates) are listed in
`.ai/factory/lanes.toml` under [protected]. The agent that writes the code may not edit the
checks that judge it. Exit code 2 blocks the tool call; stderr tells the agent why.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lanes import ROOT, load_policy, matches

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


def checkout_root(path: Path) -> Path | None:
    """The nearest folder holding `.git` (a worktree has a `.git` file): the checkout root."""
    for folder in path.parents:
        if (folder / ".git").exists():
            return folder
    return None


def relative(path_text: str) -> str | None:
    """Repo-relative POSIX path, also for files inside an agent worktree of this repo."""
    path = Path(path_text).resolve()
    root = checkout_root(path) or ROOT
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return None


def main() -> int:
    try:
        event: dict[str, Any] = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        return 0
    if event.get("tool_name") not in EDIT_TOOLS:
        return 0
    tool_input: dict[str, Any] = event.get("tool_input") or {}
    target = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not isinstance(target, str):
        return 0
    rel = relative(target)
    if rel is None:
        return 0
    hit = matches(rel, load_policy().protected)
    if hit is None:
        return 0
    print(
        f"Blocked: {rel} is protected ({hit} in .ai/factory/lanes.toml). The implementer does "
        "not edit the checks that judge its work. If the test is wrong, stop and report it: "
        "the test-author agent or a person changes protected tests.",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
