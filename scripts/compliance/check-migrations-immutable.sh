#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "$0")/../.." && pwd)"
versions="$root/database/migrations/versions"

python - "$versions" <<'PY'
import sys
from pathlib import Path

folder = Path(sys.argv[1])
revisions: list[str] = []
for path in sorted(folder.glob("*.py")):
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("revision:"):
            revisions.append(line.split("=", 1)[1].strip().strip("\"'"))
if len(revisions) != len(set(revisions)):
    raise SystemExit("duplicate Alembic revision ids")
print(f"{len(revisions)} revision(s), ids are unique")
PY

if ! command -v git >/dev/null 2>&1 || ! git -C "$root" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "no git history yet; shipped-migration diff was not compared"
  exit 0
fi

# Shipped code lives on master. origin/main is a fallback for a clone that has no master.
base=""
for candidate in origin/master origin/main; do
  if git -C "$root" rev-parse --verify --quiet "$candidate" >/dev/null; then
    base="$candidate"
    break
  fi
done
if [ -z "$base" ]; then
  echo "origin/master is not available; shipped-migration diff was not compared"
  exit 0
fi

while IFS= read -r file; do
  [ -n "$file" ] || continue
  if git -C "$root" cat-file -e "$base:$file" 2>/dev/null; then
    if ! git -C "$root" diff --quiet "$base" -- "$file"; then
      echo "shipped migration was edited: $file"
      exit 1
    fi
  fi
done < <(git -C "$root" diff --name-only "$base" -- database/migrations/versions)

echo "shipped migrations are unchanged"
