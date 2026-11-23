<#
.SYNOPSIS
  Puts the database, cache and app key secrets for one environment into its Key Vault.
  Values are generated here and never printed or written to the repository.

.DESCRIPTION
  Run after the first apply, from a machine whose address is in operator_ip_ranges (the vault
  is private otherwise), signed in as a member of the platform admins group.

  It reads the vault, PostgreSQL and Redis names from `tofu output`, then sets:
    connect-postgres-bootstrap-url              server admin; only the bootstrap Job reads it
    connect-control-plane-database-url-migrate  owner role `connect`, port 5432
    connect-platform-database-url-migrate       owner role `connect`, port 5432
    connect-control-plane-database-url          app role `connect_app`, PgBouncer 6432
    connect-platform-database-url               app role `connect_app`, PgBouncer 6432
    connect-tenant-cluster-direct-url           provisioner `connect_provisioner`, port 5432
    connect-tenant-cluster-pooled-url           PgBouncer address, no credentials
    connect-cache-url                           rediss://, port 10000
    connect-secret-key                          Fernet key for stored secrets and tokens
    platform--field-kek                         dev only: wraps the field-encryption keys (D38)
    connect-hydra-dsn                           Ory Hydra's own role `hydra` and database
    connect-hydra-secrets-system, -cookie       Hydra's encryption and cookie secrets
    connect-bff-client-secret                   the BFF's OAuth client secret in Hydra

  Role passwords are new random values. The roles themselves are created with them by the
  bootstrap Job (deploy/jobs/bootstrap), so run that Job after this script.

  Without -Rotate nothing that exists is changed. With -Rotate the role passwords and the
  bootstrap URL are replaced; run the bootstrap Job again and restart the hosts afterwards.
  The app key is never rotated here (that needs a key list, newest first).

.EXAMPLE
  powershell -File scripts/infra/database-secrets.ps1 dev
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true, Position = 0)]
  [ValidateSet("dev", "stage", "prod")]
  [string]$Environment,
  [switch]$Rotate
)

$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$module = Join-Path $root "infrastructure\providers\azure"
$wbin = Join-Path $env:ProgramFiles "Microsoft SDKs\Azure\CLI2\wbin"
if (-not (Get-Command az -ErrorAction SilentlyContinue) -and (Test-Path (Join-Path $wbin "az.cmd"))) {
  $env:Path = "$wbin;$env:Path"
}

function Stop-Script([string]$message) {
  Write-Host "error: $message" -ForegroundColor Red
  exit 1
}

function New-Password {
  # 32 random bytes, base64url: safe inside a connection URL without escaping.
  $bytes = New-Object byte[] 32
  [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
  return [Convert]::ToBase64String($bytes).TrimEnd("=").Replace("+", "-").Replace("/", "_")
}

function New-FernetKey {
  $bytes = New-Object byte[] 32
  [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
  return [Convert]::ToBase64String($bytes).Replace("+", "-").Replace("/", "_")
}

# A private folder for the value files `az` reads, so no value is ever on a command line.
$scratch = Join-Path ([System.IO.Path]::GetTempPath()) ("connect-secrets-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $scratch | Out-Null

# Windows PowerShell 5.1 turns a native command's stderr into a terminating error under
# ErrorActionPreference=Stop, even with 2>$null. A missing secret is an expected answer here.
function Invoke-Quiet([scriptblock]$command) {
  $previous = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  try { & $command 2>$null } finally { $ErrorActionPreference = $previous }
}

function Test-Secret([string]$vault, [string]$name) {
  $null = Invoke-Quiet { az keyvault secret show --vault-name $vault --name $name --query id -o tsv }
  return $LASTEXITCODE -eq 0
}

function Set-Secret([string]$vault, [string]$name, [string]$value) {
  $file = Join-Path $scratch $name
  [System.IO.File]::WriteAllText($file, $value, (New-Object System.Text.UTF8Encoding $false))
  try {
    $null = az keyvault secret set --vault-name $vault --name $name --file $file --encoding utf-8 --query id -o tsv
    if ($LASTEXITCODE -ne 0) { Stop-Script "could not set $name (are you a Key Vault Secrets Officer, and is your address allowed?)" }
  } finally {
    Remove-Item -Force $file -ErrorAction SilentlyContinue
  }
  Write-Host "  set $name"
}

try {
  $outputs = & tofu "-chdir=$module" output -json | ConvertFrom-Json
  if ($LASTEXITCODE -ne 0 -or -not $outputs) { Stop-Script "tofu output failed. Run scripts/infra/plan.ps1 $Environment first (it runs init)." }
  $vault = $outputs.key_vault_name.value
  $pg = $outputs.postgres_fqdn.value
  $redisHost = $outputs.redis_hostname.value
  $group = $outputs.resource_group_name.value
  if (-not $vault -or -not $pg) { Stop-Script "the state has no Key Vault or PostgreSQL yet. Apply first." }
  Write-Host "Key Vault $vault, PostgreSQL $pg"

  $database = @(
    "connect-postgres-bootstrap-url",
    "connect-control-plane-database-url-migrate",
    "connect-platform-database-url-migrate",
    "connect-control-plane-database-url",
    "connect-platform-database-url",
    "connect-tenant-cluster-direct-url"
  )
  $present = @($database | Where-Object { Test-Secret $vault $_ })
  if ($present.Count -gt 0 -and -not $Rotate) {
    Write-Host "Database secrets already set ($($present.Count) of $($database.Count)); leaving them. Use -Rotate to replace them."
  } else {
    $admin = az keyvault secret show --vault-name $vault --name connect-postgres-admin-password --query value -o tsv
    if ($LASTEXITCODE -ne 0 -or -not $admin) { Stop-Script "could not read connect-postgres-admin-password" }
    $adminEscaped = [Uri]::EscapeDataString($admin.Trim())
    $owner = New-Password
    $app = New-Password
    $provisioner = New-Password
    $tls = "sslmode=require"
    Write-Host "Database secrets:"
    Set-Secret $vault "connect-postgres-bootstrap-url" "postgresql+psycopg://connect_admin:$adminEscaped@${pg}:5432/postgres?$tls"
    Set-Secret $vault "connect-control-plane-database-url-migrate" "postgresql+psycopg://connect:$owner@${pg}:5432/connect_control?$tls"
    Set-Secret $vault "connect-platform-database-url-migrate" "postgresql+psycopg://connect:$owner@${pg}:5432/connect_platform?$tls"
    Set-Secret $vault "connect-control-plane-database-url" "postgresql+psycopg://connect_app:$app@${pg}:6432/connect_control?$tls"
    Set-Secret $vault "connect-platform-database-url" "postgresql+psycopg://connect_app:$app@${pg}:6432/connect_platform?$tls"
    Set-Secret $vault "connect-tenant-cluster-direct-url" "postgresql+psycopg://connect_provisioner:$provisioner@${pg}:5432/postgres?$tls"
    Remove-Variable admin, adminEscaped, owner, app, provisioner
    Write-Host "Next: run the bootstrap Job so the roles get these passwords."
  }

  if (-not (Test-Secret $vault "connect-tenant-cluster-pooled-url")) {
    Set-Secret $vault "connect-tenant-cluster-pooled-url" "postgresql+psycopg://${pg}:6432?sslmode=require"
  }

  if ($redisHost -and ($Rotate -or -not (Test-Secret $vault "connect-cache-url"))) {
    $redisName = $redisHost.Split(".")[0]
    $key = Invoke-Quiet { az redisenterprise database list-keys --cluster-name $redisName --resource-group $group --query primaryKey -o tsv }
    if ($LASTEXITCODE -ne 0 -or -not $key) {
      Write-Host "  could not read the Redis key (az extension add --name redisenterprise); connect-cache-url not set" -ForegroundColor Yellow
    } else {
      Set-Secret $vault "connect-cache-url" "rediss://:$([Uri]::EscapeDataString($key.Trim()))@${redisHost}:10000/0"
      Remove-Variable key
    }
  }

  if (-not (Test-Secret $vault "connect-secret-key")) {
    Set-Secret $vault "connect-secret-key" (New-FernetKey)
  }

  # Ory Hydra: its own role and database (the bootstrap Job creates them with this DSN), the
  # system secret that encrypts its data, the cookie secret, and the BFF's OAuth client secret
  # (registered in Hydra by deploy/addons/hydra). Never rotated here except the DSN password.
  if ($Rotate -or -not (Test-Secret $vault "connect-hydra-dsn")) {
    $hydra = New-Password
    Set-Secret $vault "connect-hydra-dsn" "postgres://hydra:$hydra@${pg}:5432/connect_hydra?sslmode=require"
    Remove-Variable hydra
  }
  foreach ($name in "connect-hydra-secrets-system", "connect-hydra-secrets-cookie", "connect-bff-client-secret") {
    if (-not (Test-Secret $vault $name)) { Set-Secret $vault $name (New-Password) }
  }

  # The key that wraps each organization's field-encryption data keys (D38). dev only keeps
  # it as a secret (CONNECT_FIELD_KEK=secret:platform/field-kek); stage and prod use a Key
  # Vault key instead. Never rotated here: data keys wrapped by it would stop opening.
  if ($Environment -eq "dev" -and -not (Test-Secret $vault "platform--field-kek")) {
    $kek = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($kek)
    Set-Secret $vault "platform--field-kek" ([Convert]::ToBase64String($kek))
    Remove-Variable kek
  }
  Write-Host "Done. No value was printed or saved." -ForegroundColor Green
} finally {
  Remove-Item -Recurse -Force $scratch -ErrorAction SilentlyContinue
}
