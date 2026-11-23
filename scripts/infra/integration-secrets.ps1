<#
.SYNOPSIS
  Puts the integration keys and their ids for one environment into its Key Vault. Values
  are read from an env file on this machine and never printed or written to the repository.

.DESCRIPTION
  Run after database-secrets.ps1, from a machine whose address the vault allows, signed in as
  a member of the platform admins group. For each Key Vault name below it takes the first of
  the listed env names that has a value in -FromEnvFile. A name with no value is skipped and
  reported, so a service can be left out of an environment.

  The ids (tenant, client, phone number, assistant) are not secret, but tenant ids are kept
  out of committed files, so they live in Key Vault with the keys.

  connect-intelligence-api-key is generated here: it is only shared between our own hosts.

  Without -Rotate nothing that exists is changed.

.EXAMPLE
  powershell -File scripts/infra/integration-secrets.ps1 dev -FromEnvFile .env
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true, Position = 0)]
  [ValidateSet("dev", "stage", "prod")]
  [string]$Environment,
  [Parameter(Mandatory = $true)]
  [string]$FromEnvFile,
  [switch]$Rotate
)

$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$module = Join-Path $root "infrastructure\providers\azure"
$wbin = Join-Path $env:ProgramFiles "Microsoft SDKs\Azure\CLI2\wbin"
if (-not (Get-Command az -ErrorAction SilentlyContinue) -and (Test-Path (Join-Path $wbin "az.cmd"))) {
  $env:Path = "$wbin;$env:Path"
}

# Key Vault name -> env names to read it from, first with a value wins.
$sources = [ordered]@{
  "connect-azure-openai-api-key"             = @("CONNECT_AZURE_OPENAI_API_KEY", "AZURE_OPENAI_API_KEY", "AZURE_OPENAI_KEY")
  "connect-azure-openai-endpoint"            = @("CONNECT_AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_ENDPOINT")
  "connect-graph-tenant-id"                  = @("CONNECT_GRAPH_TENANT_ID")
  "connect-graph-client-id"                  = @("CONNECT_GRAPH_CLIENT_ID")
  "connect-graph-client-secret"              = @("CONNECT_GRAPH_CLIENT_SECRET")
  "connect-email-from"                       = @("CONNECT_EMAIL_FROM")
  "connect-concierge-leads-to"               = @("CONNECT_CONCIERGE_LEADS_TO")
  "connect-outreach-microsoft-client-id"     = @("CONNECT_OUTREACH_MICROSOFT_CLIENT_ID")
  "connect-outreach-microsoft-client-secret" = @("CONNECT_OUTREACH_MICROSOFT_CLIENT_SECRET")
  "connect-vapi-api-key"                     = @("CONNECT_VAPI_API_KEY")
  "connect-vapi-phone-number-id"             = @("CONNECT_VAPI_PHONE_NUMBER_ID")
  "connect-vapi-concierge-assistant-id"      = @("CONNECT_VAPI_CONCIERGE_ASSISTANT_ID")
  "connect-sentry-dsn"                       = @("CONNECT_SENTRY_DSN")
  "connect-anthropic-api-key"                = @("CONNECT_ANTHROPIC_API_KEY")
  "connect-twilio-auth-token"                = @("CONNECT_TWILIO_AUTH_TOKEN")
  "connect-fluidpay-api-key"                 = @("CONNECT_FLUIDPAY_API_KEY")
}

function Stop-Script([string]$message) {
  Write-Host "error: $message" -ForegroundColor Red
  exit 1
}

# Windows PowerShell 5.1 turns a native command's stderr into a terminating error under
# ErrorActionPreference=Stop, even with 2>$null. A missing secret is an expected answer here.
function Invoke-Quiet([scriptblock]$command) {
  $previous = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  try { & $command 2>$null } finally { $ErrorActionPreference = $previous }
}

function Read-EnvFile([string]$path) {
  $values = @{}
  foreach ($line in [System.IO.File]::ReadAllLines($path)) {
    $match = [regex]::Match($line, '^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$')
    if (-not $match.Success) { continue }
    $value = $match.Groups[2].Value.Trim()
    if ($value.Length -ge 2 -and (($value[0] -eq '"' -and $value[-1] -eq '"') -or ($value[0] -eq "'" -and $value[-1] -eq "'"))) {
      $value = $value.Substring(1, $value.Length - 2)
    }
    $values[$match.Groups[1].Value] = $value
  }
  return $values
}

$scratch = Join-Path ([System.IO.Path]::GetTempPath()) ("connect-secrets-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $scratch | Out-Null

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
  if (-not (Test-Path $FromEnvFile)) { Stop-Script "$FromEnvFile not found" }
  $outputs = & tofu "-chdir=$module" output -json | ConvertFrom-Json
  if ($LASTEXITCODE -ne 0 -or -not $outputs) { Stop-Script "tofu output failed. Run scripts/infra/plan.ps1 $Environment first." }
  $vault = $outputs.key_vault_name.value
  if (-not $vault) { Stop-Script "the state has no Key Vault yet. Apply first." }
  Write-Host "Key Vault $vault"

  $values = Read-EnvFile (Resolve-Path $FromEnvFile)
  $skipped = @()
  foreach ($name in $sources.Keys) {
    $value = $sources[$name] | ForEach-Object { $values[$_] } | Where-Object { $_ } | Select-Object -First 1
    if (-not $value) { $skipped += $name; continue }
    if (-not $Rotate -and (Test-Secret $vault $name)) { Write-Host "  kept $name"; continue }
    Set-Secret $vault $name $value
  }
  Remove-Variable values, value -ErrorAction SilentlyContinue

  if ($Rotate -or -not (Test-Secret $vault "connect-intelligence-api-key")) {
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    Set-Secret $vault "connect-intelligence-api-key" ([Convert]::ToBase64String($bytes).TrimEnd("=").Replace("+", "-").Replace("/", "_"))
    Remove-Variable bytes
  } else { Write-Host "  kept connect-intelligence-api-key" }

  if ($skipped.Count -gt 0) {
    Write-Host "Not in $FromEnvFile, so not set (that service stays off unless the overlay still asks for it):" -ForegroundColor Yellow
    $skipped | ForEach-Object { Write-Host "  $_" }
  }
  Write-Host "Done. No value was printed or saved." -ForegroundColor Green
} finally {
  Remove-Item -Recurse -Force $scratch -ErrorAction SilentlyContinue
}
