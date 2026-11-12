$ErrorActionPreference = "Stop"
Set-Location (Resolve-Path (Join-Path $PSScriptRoot "..\.."))
uv sync --all-packages --group dev
if (Get-Command pnpm -ErrorAction SilentlyContinue) {
  pnpm install
  pnpm --filter @connect/shared-ui build:tokens
} else {
  Write-Host "pnpm is not on PATH. Install it, then run pnpm install."
}
Write-Host "Python workspace is ready. Start Postgres with: docker compose up -d"
