<#
.SYNOPSIS
  A separate local PostgreSQL for the database tests, for machines without Docker.

.DESCRIPTION
  Runs a second PostgreSQL server from the installed binaries, on its own port and in
  its own data folder, so the tests never touch the development database. The server
  listens on localhost only. Its password is the same throwaway one Docker Compose and
  the pipeline use. Nothing in it is worth keeping: delete the folder to start over.

  Start it, then run the tests:

    .\scripts\setup\test-db.ps1 start
    $env:CONNECT_TEST_DATABASE_URL = (.\scripts\setup\test-db.ps1 url)
    uv run pytest

  It does not start with Windows. Run `start` again after a restart.

.PARAMETER Action
  start   Create the server on first use, then start it.
  stop    Stop it.
  status  Say whether it is running.
  url     Print the value for CONNECT_TEST_DATABASE_URL.
#>
param(
    [ValidateSet("start", "stop", "status", "url")]
    [string]$Action = "start"
)

$ErrorActionPreference = "Stop"

$Port = 5544
$Root = Join-Path $env:LOCALAPPDATA "connect-test-pg"
$Data = Join-Path $Root "data"
$Log = Join-Path $Root "server.log"
$Url = "postgresql+psycopg://connect:connect@localhost:$Port/connect"

function Get-PostgresBin {
    # An existing data directory only starts with the major version that created it.
    $versionFile = Join-Path $Data "PG_VERSION"
    if (Test-Path $versionFile) {
        $major = (Get-Content $versionFile -TotalCount 1).Trim()
        $matching = Join-Path "C:\Program Files\PostgreSQL" "$major\bin"
        if (Test-Path $matching) { return $matching }
        throw "The test data in $Data was made by PostgreSQL $major, which is not installed."
    }
    $install = Get-ChildItem "C:\Program Files\PostgreSQL" -Directory -ErrorAction SilentlyContinue |
        Sort-Object { [int]($_.Name -replace "\D", "") } -Descending |
        Select-Object -First 1
    if (-not $install) {
        throw "PostgreSQL is not installed under C:\Program Files\PostgreSQL."
    }
    return Join-Path $install.FullName "bin"
}

function Test-Running([string]$Bin) {
    & (Join-Path $Bin "pg_isready.exe") -h localhost -p $Port *> $null
    return $LASTEXITCODE -eq 0
}

if ($Action -eq "url") {
    Write-Output $Url
    return
}

$Bin = Get-PostgresBin

switch ($Action) {
    "status" {
        if (Test-Running $Bin) { Write-Output "Running on port $Port." }
        else { Write-Output "Not running." }
    }
    "stop" {
        if (Test-Path $Data) {
            & (Join-Path $Bin "pg_ctl.exe") -D $Data -m fast -w stop
        }
        else { Write-Output "Nothing to stop: $Data does not exist." }
    }
    "start" {
        $created = $false
        if (-not (Test-Path (Join-Path $Data "PG_VERSION"))) {
            New-Item -ItemType Directory -Force $Root | Out-Null
            $passwordFile = Join-Path $Root "pw.txt"
            Set-Content -Path $passwordFile -Value "connect" -NoNewline -Encoding ascii
            try {
                & (Join-Path $Bin "initdb.exe") -D $Data -U connect --pwfile=$passwordFile `
                    --auth=scram-sha-256 -E UTF8 --locale=C | Out-Null
                if ($LASTEXITCODE -ne 0) { throw "initdb failed." }
            }
            finally {
                Remove-Item $passwordFile -ErrorAction SilentlyContinue
            }
            $created = $true
        }
        if (-not (Test-Running $Bin)) {
            # Wait for pg_ctl itself, not with -Wait: that would also wait for the server
            # it leaves running, and never return.
            $starter = Start-Process -FilePath (Join-Path $Bin "pg_ctl.exe") -WindowStyle Hidden -PassThru `
                -ArgumentList @("-D", "`"$Data`"", "-l", "`"$Log`"", "-o", "`"-p $Port -c listen_addresses=localhost`"", "-w", "start")
            if (-not $starter.WaitForExit(60000)) { throw "pg_ctl did not finish. See $Log." }
            if (-not (Test-Running $Bin)) { throw "The server did not start. See $Log." }
        }
        $env:PGPASSWORD = "connect"
        try {
            $exists = & (Join-Path $Bin "psql.exe") -h localhost -p $Port -U connect -d postgres `
                -Atc "select 1 from pg_database where datname = 'connect'"
            if ($exists -ne "1") {
                & (Join-Path $Bin "createdb.exe") -h localhost -p $Port -U connect connect
            }
        }
        finally {
            Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
        }
        if ($created) { Write-Output "Created a new test server in $Root." }
        Write-Output "Running on port $Port."
        Write-Output "Set CONNECT_TEST_DATABASE_URL to: $Url"
    }
}
