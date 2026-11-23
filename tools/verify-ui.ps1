<#
.SYNOPSIS
  Verifies the ui/ workspace: frozen install, lint, typecheck, unit tests, web builds.

.DESCRIPTION
  The frontend gate from blueprint chapter 14 §5. Run from anywhere; it works from the
  repository root. pnpm comes from corepack when it is not on PATH.

  -E2E also runs the Playwright smoke tests against each app's built preview. Set
  PLAYWRIGHT_CHANNEL=chrome (or msedge) to use an installed browser instead of
  `playwright install chromium`.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File tools/verify-ui.ps1
  powershell -NoProfile -ExecutionPolicy Bypass -File tools/verify-ui.ps1 -E2E
#>
[CmdletBinding()]
param(
  [switch]$E2E
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
$env:COREPACK_ENABLE_DOWNLOAD_PROMPT = "0"

# pnpm directly when installed, otherwise through corepack.
$pnpm = @("corepack", "pnpm")
if (Get-Command pnpm -ErrorAction SilentlyContinue) { $pnpm = @("pnpm") }
$env:PNPM_COMMAND = ($pnpm -join " ")

function Invoke-Step {
  param([string]$Name, [string[]]$Arguments)
  Write-Host ""
  Write-Host "==> $Name" -ForegroundColor Cyan
  $started = Get-Date
  $exe = $pnpm[0]
  $rest = @()
  if ($pnpm.Length -gt 1) { $rest += $pnpm[1..($pnpm.Length - 1)] }
  & $exe @rest @Arguments
  if ($LASTEXITCODE -ne 0) {
    Write-Host "FAILED: $Name (exit $LASTEXITCODE)" -ForegroundColor Red
    exit $LASTEXITCODE
  }
  $seconds = [int]((Get-Date) - $started).TotalSeconds
  Write-Host "ok: $Name (${seconds}s)" -ForegroundColor Green
}

$webApps = @("--filter", "@connect/marketing-web", "--filter", "@connect/main-web", "--filter", "@connect/admin-web")

Invoke-Step "frozen install" @("install", "--frozen-lockfile")
Invoke-Step "lint" @("-r", "--if-present", "run", "lint")
Invoke-Step "typecheck" @("-r", "--if-present", "run", "typecheck")
Invoke-Step "unit tests" @("-r", "--if-present", "run", "test")
Invoke-Step "build web apps" ($webApps + @("run", "build"))

if ($E2E) {
  foreach ($app in @("marketing-web", "main-web", "admin-web")) {
    Invoke-Step "e2e $app" @("--filter", "@connect/ui-tests", "exec", "playwright", "test", "-c", "e2e/$app/playwright.config.ts")
  }
}

Write-Host ""
Write-Host "verify-ui passed" -ForegroundColor Green
