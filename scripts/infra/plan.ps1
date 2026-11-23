<#
.SYNOPSIS
  OpenTofu plan for one environment, with the ids from ids.local.tfvars. Changes nothing in Azure.

.DESCRIPTION
  1. Checks you are signed in (az login) and that scripts/infra/env_settings.py has written
     infrastructure/environments/<env>/ids.local.tfvars.
  2. tofu init against the environment's state account (backend.hcl).
  3. With -ImportResourceGroup: records the existing rg-connect-<env> in the state if it is not
     there yet. That writes the state file only; nothing in Azure changes.
  4. tofu plan, saved outside the repository (plan files hold secrets), and prints the apply
     command. Applying is a separate, deliberate step.

  Resource provider registration is left off (ARM_RESOURCE_PROVIDER_REGISTRATIONS=none): the
  providers are registered once by hand (access request part A1).

.PARAMETER OperatorIp
  This machine's public IPv4 address. Key Vault and the registry accept only private traffic;
  the first apply runs from outside the VNet, so its address is allowed for that run. Plan again
  without it after the apply to take it away.

.EXAMPLE
  powershell -File scripts/infra/plan.ps1 dev -ImportResourceGroup -OperatorIp 203.0.113.7
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true, Position = 0)]
  [ValidateSet("dev", "stage", "prod")]
  [string]$Environment,
  [string]$OperatorIp = "",
  [switch]$ImportResourceGroup,
  [string]$PlanDirectory = (Join-Path $env:LOCALAPPDATA "connect-dev\tofu")
)

$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$module = Join-Path $root "infrastructure\providers\azure"
$envDir = Join-Path $root "infrastructure\environments\$Environment"
$shared = Join-Path $envDir "terraform.tfvars"
$ids = Join-Path $envDir "ids.local.tfvars"
$backend = Join-Path $envDir "backend.hcl"

function Stop-Plan([string]$message) {
  Write-Host "error: $message" -ForegroundColor Red
  exit 1
}

if (-not (Get-Command tofu -ErrorAction SilentlyContinue)) { Stop-Plan "OpenTofu (tofu) is not on PATH." }
# A terminal opened before the Azure CLI was installed does not have it on PATH yet.
$wbin = Join-Path $env:ProgramFiles "Microsoft SDKs\Azure\CLI2\wbin"
if (-not (Get-Command az -ErrorAction SilentlyContinue) -and (Test-Path (Join-Path $wbin "az.cmd"))) {
  $env:Path = "$wbin;$env:Path"
}
if (-not (Get-Command az -ErrorAction SilentlyContinue)) { Stop-Plan "The Azure CLI (az) is not installed." }
if (-not (Test-Path $ids)) {
  Stop-Plan "$ids is missing. Run: uv run python scripts/infra/env_settings.py $Environment --help"
}

$subscription = (Select-String -Path $ids -Pattern '^subscription_id\s*=\s*"([0-9a-f-]{36})"').Matches |
  Select-Object -First 1 | ForEach-Object { $_.Groups[1].Value }
if (-not $subscription) { Stop-Plan "No subscription_id in $ids." }

$account = az account show --query id -o tsv 2>$null
if ($LASTEXITCODE -ne 0 -or -not $account) { Stop-Plan "Not signed in. Run az login first." }
if ($account.Trim().ToLower() -ne $subscription) {
  Stop-Plan "Signed in to another subscription. Run: az account set --subscription $subscription"
}

$varFiles = @("-var-file=$shared", "-var-file=$ids")
New-Item -ItemType Directory -Force -Path $PlanDirectory | Out-Null
if ($OperatorIp) {
  if ($OperatorIp -notmatch '^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$') { Stop-Plan "-OperatorIp must be one IPv4 address." }
  $operator = Join-Path $PlanDirectory "$Environment.operator.tfvars"
  Set-Content -Path $operator -Value "operator_ip_ranges = [`"$OperatorIp/32`"]" -Encoding ascii
  $varFiles += "-var-file=$operator"
}

$env:ARM_RESOURCE_PROVIDER_REGISTRATIONS = "none"
Remove-Item Env:ARM_SKIP_PROVIDER_REGISTRATION -ErrorAction SilentlyContinue

Write-Host "== tofu init ($Environment state)" -ForegroundColor Cyan
& tofu "-chdir=$module" init -input=false -reconfigure "-backend-config=$backend"
if ($LASTEXITCODE -ne 0) { Stop-Plan "tofu init failed. Is your account in the platform admins group, with Storage Blob Data Contributor on the state account?" }

if ($ImportResourceGroup) {
  $address = "module.resource_group.azurerm_resource_group.this"
  $known = & tofu "-chdir=$module" state list 2>$null
  if ($known -contains $address) {
    Write-Host "rg-connect-$Environment is already in the state."
  } else {
    Write-Host "== recording the existing rg-connect-$Environment in the state (no change in Azure)" -ForegroundColor Cyan
    & tofu "-chdir=$module" import -input=false @varFiles $address "/subscriptions/$subscription/resourceGroups/rg-connect-$Environment"
    if ($LASTEXITCODE -ne 0) { Stop-Plan "tofu import failed." }
  }
}

$plan = Join-Path $PlanDirectory "$Environment.tfplan"
Write-Host "== tofu plan" -ForegroundColor Cyan
& tofu "-chdir=$module" plan -input=false @varFiles "-out=$plan"
if ($LASTEXITCODE -ne 0) { Stop-Plan "tofu plan failed." }

Write-Host ""
Write-Host "Plan saved to $plan (outside the repository; it holds secrets)." -ForegroundColor Green
Write-Host "Nothing has changed in Azure. To apply exactly this plan, after review:"
Write-Host "  tofu -chdir=`"$module`" apply `"$plan`""
if ($OperatorIp) {
  Write-Host "Afterwards plan and apply again without -OperatorIp to take $OperatorIp off Key Vault and the registry."
}
