<#
.SYNOPSIS
  Run Ory Hydra locally for the platform login (ADR-003), on its own database.

.DESCRIPTION
  start   Create the `connect_hydra` database and `hydra` role on the local PostgreSQL 18
          (port 5418) if missing, run Hydra's migrations, and start `hydra serve all` hidden,
          with logs in %LOCALAPPDATA%\connect-dev\hydra.*.log. Public port 4444, admin 4445.
  stop    Stop the Hydra process.
  status  Say whether it answers.

  The Hydra database password and system secret are generated once and kept in
  %LOCALAPPDATA%\connect-dev\hydra-local.json, outside the repository. Needs the PostgreSQL 18
  superuser password in %LOCALAPPDATA%\connect-dev\pg18-postgres-password.txt.
#>
param([ValidateSet("start", "stop", "status")][string]$Command = "status")

$ErrorActionPreference = "Stop"
$dir = Join-Path $env:LOCALAPPDATA "connect-dev"
$hydra = Join-Path $dir "hydra\hydra.exe"
$config = Join-Path $PSScriptRoot "..\..\infrastructure\local\hydra\hydra.yml"
$state = Join-Path $dir "hydra-local.json"
$psql = "C:\Program Files\PostgreSQL\18\bin\psql.exe"

function New-Secret([int]$length) {
    -join ((48..57) + (65..90) + (97..122) | Get-Random -Count $length | ForEach-Object { [char]$_ })
}

function Test-Hydra {
    try { (Invoke-WebRequest "http://127.0.0.1:4445/health/ready" -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200 }
    catch { $false }
}

switch ($Command) {
    "status" {
        if (Test-Hydra) { "Hydra is running (public 4444, admin 4445)." } else { "Hydra is not running." }
    }
    "stop" {
        Get-Process hydra -ErrorAction SilentlyContinue | Stop-Process -Force
        "Hydra stopped."
    }
    "start" {
        if (Test-Hydra) { "Hydra is already running."; return }
        if (-not (Test-Path $hydra)) { throw "Hydra is not installed at $hydra" }
        if (Test-Path $state) {
            $values = Get-Content $state -Raw | ConvertFrom-Json
        } else {
            $values = [pscustomobject]@{ password = (New-Secret 28); system = (New-Secret 40) }
            $values | ConvertTo-Json | Set-Content $state -Encoding ascii
        }
        $env:PGPASSWORD = (Get-Content (Join-Path $dir "pg18-postgres-password.txt") -Raw).Trim()
        $role = & $psql -h 127.0.0.1 -p 5418 -U postgres -tAc "select 1 from pg_roles where rolname='hydra'"
        $verb = if ($role) { "ALTER" } else { "CREATE" }
        & $psql -h 127.0.0.1 -p 5418 -U postgres -qc "$verb ROLE hydra WITH LOGIN NOSUPERUSER PASSWORD '$($values.password)'" | Out-Null
        $db = & $psql -h 127.0.0.1 -p 5418 -U postgres -tAc "select 1 from pg_database where datname='connect_hydra'"
        if (-not $db) { & $psql -h 127.0.0.1 -p 5418 -U postgres -qc "CREATE DATABASE connect_hydra OWNER hydra" | Out-Null }
        Remove-Item Env:\PGPASSWORD
        $env:DSN = "postgres://hydra:$($values.password)@127.0.0.1:5418/connect_hydra?sslmode=disable"
        $env:SECRETS_SYSTEM = $values.system
        # Hydra logs to stderr; judge it by its exit code.
        $ErrorActionPreference = "Continue"
        & $hydra migrate sql up -e --yes *> (Join-Path $dir "hydra.migrate.log")
        if ($LASTEXITCODE -ne 0) { throw "Hydra migrations failed; see $dir\hydra.migrate.log" }
        $ErrorActionPreference = "Stop"
        Start-Process $hydra -ArgumentList "serve", "all", "--dev", "--config", (Resolve-Path $config) `
            -WindowStyle Hidden `
            -RedirectStandardOutput (Join-Path $dir "hydra.out.log") `
            -RedirectStandardError (Join-Path $dir "hydra.err.log")
        foreach ($i in 1..20) { if (Test-Hydra) { break }; Start-Sleep -Milliseconds 500 }
        if (Test-Hydra) { "Hydra is running (public 4444, admin 4445)." } else { throw "Hydra did not start; see $dir\hydra.err.log" }
    }
}
