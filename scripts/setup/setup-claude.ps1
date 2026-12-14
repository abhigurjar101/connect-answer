<#
.SYNOPSIS
  Installs the team's Claude Code plugins for Connect Answer AI on this machine.

.DESCRIPTION
  Reads .claude/settings.json (extraKnownMarketplaces and enabledPlugins), adds each
  marketplace, installs each plugin for this checkout (local scope, so the committed
  settings file is not rewritten), installs the language servers the LSP plugins need,
  and then runs check-claude.ps1. Safe to run again after every pull.
  Skills and agents under .claude/ need nothing: they come with the checkout.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\setup\setup-claude.ps1
#>
$ErrorActionPreference = 'Stop'
$root = Resolve-Path (Join-Path $PSScriptRoot '..\..')
$failed = 0

if (-not (Get-Command claude -ErrorAction SilentlyContinue)) {
    Write-Host "Claude Code CLI not found. Install it first: npm install -g @anthropic-ai/claude-code" -ForegroundColor Red
    exit 1
}

# Native tools write progress to stderr; do not let that stop the script.
$ErrorActionPreference = 'Continue'

# Marketplaces pinned to a commit SHA need Claude Code 2.1.324 or later.
$version = [version](((& claude --version 2>&1 | Out-String) -replace '^\s*([0-9.]+).*$', '$1').Trim())
if ($version -lt [version]'2.1.324') {
    Write-Host "Claude Code $version is too old for pinned marketplaces; updating"
    & claude update 2>&1 | Out-Null
}

$settings = Get-Content -Raw -LiteralPath (Join-Path $root '.claude\settings.json') | ConvertFrom-Json

Write-Host "Language servers"
$npmTools = @{ 'pyright-langserver' = 'pyright'; 'typescript-language-server' = 'typescript-language-server typescript' }
foreach ($bin in $npmTools.Keys) {
    if (Get-Command $bin -ErrorAction SilentlyContinue) { Write-Host "  [ok]   $bin" -ForegroundColor Green; continue }
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { Write-Host "  [miss] $bin (npm not on PATH)" -ForegroundColor Yellow; $failed++; continue }
    Write-Host "  installing $($npmTools[$bin]) with npm -g"
    & npm install -g $npmTools[$bin].Split(' ') | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Host "  [fail] npm install $($npmTools[$bin])" -ForegroundColor Red; $failed++ }
}

Write-Host "Marketplaces"
$known = & claude plugin marketplace list 2>&1 | Out-String
foreach ($m in $settings.extraKnownMarketplaces.PSObject.Properties) {
    $repo = $m.Value.source.repo
    if ($m.Value.source.ref) {
        # Pinned to a reviewed commit: re-add so this machine matches the pin.
        # --scope user only: without it, remove also deletes the committed project entry.
        & claude plugin marketplace remove $m.Name --scope user 2>&1 | Out-Null
        $repo = "$repo#$($m.Value.source.ref)"
    } elseif ($known -match "(?m)^\W*$([regex]::Escape($m.Name))\s*$") { Write-Host "  [ok]   $($m.Name) (already added)" -ForegroundColor Green; continue }
    $out = & claude plugin marketplace add $repo 2>&1 | Out-String
    if ($LASTEXITCODE -eq 0 -or $out -match 'already') { Write-Host "  [ok]   $($m.Name) ($repo)" -ForegroundColor Green }
    else { Write-Host "  [fail] $($m.Name): $($out.Trim())" -ForegroundColor Red; $failed++ }
}

Write-Host "Plugins"
Push-Location $root
try {
    foreach ($p in $settings.enabledPlugins.PSObject.Properties) {
        if (-not $p.Value) { continue }
        $out = & claude plugin install $p.Name --scope local 2>&1 | Out-String
        if ($LASTEXITCODE -eq 0) { Write-Host "  [ok]   $($p.Name)" -ForegroundColor Green }
        else { Write-Host "  [fail] $($p.Name): $($out.Trim())" -ForegroundColor Red; $failed++ }
    }
} finally { Pop-Location }

Write-Host ""
& (Join-Path $PSScriptRoot 'check-claude.ps1')
if ($failed -gt 0 -or $LASTEXITCODE -ne 0) { exit 1 }
Write-Host "Restart Claude Code (or run /reload-plugins) so the plugins load." -ForegroundColor Green
