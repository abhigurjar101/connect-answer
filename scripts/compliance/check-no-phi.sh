#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$root"

if command -v git >/dev/null 2>&1 && git ls-files --error-unmatch .env >/dev/null 2>&1; then
  echo ".env must stay untracked"
  exit 1
fi

if grep -R -n -E \
  --exclude-dir=.venv \
  --exclude-dir=node_modules \
  --exclude-dir=.git \
  --exclude=check-no-phi.sh \
  '\b[0-9]{3}-[0-9]{2}-[0-9]{4}\b' .; then
  echo "Found an SSN-shaped number. Remove it or replace it with synthetic data."
  exit 1
fi

echo "PHI pattern scan passed"
