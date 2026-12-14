<#
.SYNOPSIS
  Checks that this machine has the team's Claude Code setup for Connect Answer AI.

.DESCRIPTION
  Report only; changes nothing. Exits 1 if anything is missing.
  Skills, agents, hooks and permissions come from the committed .claude folder, so a
  current checkout is enough for those. The Stop hook runs scripts/factory/verify.py
  through uv, so uv and a synced environment are needed too.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\setup\check-claude.ps1
#>
$ErrorActionPreference = 'Stop'
$root = Resolve-Path (Join-Path $PSScriptRoot '..\..')
$problems = 0

function Write-Ok($msg)   { Write-Host "  [ok]   $msg" -ForegroundColor Green }
function Write-Miss($msg) { Write-Host "  [miss] $msg" -ForegroundColor Yellow; $script:problems++ }

Write-Host "Claude Code team setup ($root)"

Write-Host "Tools"
foreach ($t in 'git', 'uv', 'pnpm') {
    if (Get-Command $t -ErrorAction SilentlyContinue) { Write-Ok $t } else { Write-Miss "$t not on PATH - run scripts\setup\bootstrap.ps1" }
}
if (Test-Path -LiteralPath (Join-Path $root '.venv')) { Write-Ok ".venv (uv sync done)" } else { Write-Miss ".venv missing - run scripts\setup\bootstrap.ps1" }

Write-Host "Team config (committed)"
foreach ($f in 'AGENTS.md', 'CLAUDE.md', '.claude\settings.json', '.ai\factory\lanes.toml', 'scripts\factory\verify.py') {
    if (Test-Path -LiteralPath (Join-Path $root $f)) { Write-Ok $f } else { Write-Miss "$f missing - pull the latest main" }
}

$skills = @(Get-ChildItem -Path (Join-Path $root '.claude\skills') -Filter SKILL.md -Recurse -ErrorAction SilentlyContinue)
$agents = @(Get-ChildItem -Path (Join-Path $root '.claude\agents') -Filter *.md -ErrorAction SilentlyContinue)
if ($skills.Count -gt 0) { Write-Ok "$($skills.Count) skills in .claude\skills" } else { Write-Miss "no skills in .claude\skills - pull the latest main" }
if ($agents.Count -gt 0) { Write-Ok "$($agents.Count) agents in .claude\agents" } else { Write-Miss "no agents in .claude\agents - pull the latest main" }

Write-Host "Team plugins (installed per machine)"
if (-not (Get-Command claude -ErrorAction SilentlyContinue)) {
    Write-Miss "claude CLI not on PATH - install Claude Code, then run scripts\setup\setup-claude.ps1"
} else {
    $wanted = (Get-Content -Raw -LiteralPath (Join-Path $root '.claude\settings.json') | ConvertFrom-Json).enabledPlugins.PSObject.Properties |
        Where-Object { $_.Value } | ForEach-Object { $_.Name }
    $installedFile = Join-Path $env:USERPROFILE '.claude\plugins\installed_plugins.json'
    $installed = @{}
    if (Test-Path -LiteralPath $installedFile) {
        $data = Get-Content -Raw -LiteralPath $installedFile | ConvertFrom-Json
        foreach ($prop in $data.plugins.PSObject.Properties) {
            foreach ($entry in $prop.Value) {
                if ($entry.scope -eq 'user' -or ($entry.projectPath -and ((Resolve-Path -LiteralPath $entry.projectPath -ErrorAction SilentlyContinue).Path -eq $root.Path))) {
                    $installed[$prop.Name] = $true
                }
            }
        }
    }
    foreach ($p in $wanted) {
        if ($installed.ContainsKey($p)) { Write-Ok $p } else { Write-Miss "$p not installed - run scripts\setup\setup-claude.ps1" }
    }
    foreach ($bin in 'pyright-langserver', 'typescript-language-server') {
        if (Get-Command $bin -ErrorAction SilentlyContinue) { Write-Ok $bin } else { Write-Miss "$bin not on PATH (LSP plugins need it) - run scripts\setup\setup-claude.ps1" }
    }
}

Write-Host ""
if ($problems -gt 0) {
    Write-Host "$problems item(s) need attention." -ForegroundColor Yellow
    exit 1
}
Write-Host "All set. Open Claude Code in this folder and trust it." -ForegroundColor Green
