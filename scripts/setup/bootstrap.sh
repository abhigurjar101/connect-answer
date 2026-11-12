#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
uv sync --all-packages --group dev
corepack enable
corepack prepare pnpm@10.20.0 --activate
pnpm install
pnpm --filter @connect/shared-ui build:tokens
