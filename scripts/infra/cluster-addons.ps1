<#
.SYNOPSIS
  Mirrors the cluster add-on images into the environment's ACR and installs the add-ons
  (Argo CD, Kyverno, the OpenTelemetry collector) from pinned Helm charts.

.DESCRIPTION
  mirror   az acr import every image in deploy/addons/images.txt (server side; nothing passes
           through this machine). Safe to run again.
  install  helm upgrade --install each add-on with deploy/addons/<chart>.values.yaml, every image
           taken from the environment's ACR.

  Needs az (signed in), helm, kubectl and kubelogin, with the current kubectl context on the
  environment's cluster (az aks get-credentials ...; kubelogin convert-kubeconfig -l azurecli).
  The chart versions here and the image tags in images.txt change together.

.EXAMPLE
  powershell -File scripts/infra/cluster-addons.ps1 dev mirror
  powershell -File scripts/infra/cluster-addons.ps1 dev install
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true, Position = 0)]
  [ValidateSet("dev", "stage", "prod")]
  [string]$Environment,
  [Parameter(Mandatory = $true, Position = 1)]
  [ValidateSet("mirror", "install")]
  [string]$Action
)

$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$addons = Join-Path $root "deploy\addons"
$module = Join-Path $root "infrastructure\providers\azure"
foreach ($dir in (Join-Path $env:ProgramFiles "Microsoft SDKs\Azure\CLI2\wbin"), (Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links")) {
  if (Test-Path $dir) { $env:Path = "$dir;$env:Path" }
}

$charts = @(
  @{ name = "argocd"; chart = "argo/argo-cd"; version = "10.18.2"; namespace = "argocd"; values = "argo-cd.values.yaml" },
  @{ name = "kyverno"; chart = "kyverno/kyverno"; version = "3.10.0"; namespace = "kyverno"; values = "kyverno.values.yaml" },
  @{ name = "otel-collector"; chart = "open-telemetry/opentelemetry-collector"; version = "0.180.0"; namespace = "observability"; values = "opentelemetry-collector.values.yaml" }
)

function Stop-Script([string]$message) {
  Write-Host "error: $message" -ForegroundColor Red
  exit 1
}

$server = (& tofu "-chdir=$module" output -raw acr_login_server).Trim()
if ($LASTEXITCODE -ne 0 -or -not $server) { Stop-Script "tofu output acr_login_server failed. Run scripts/infra/plan.ps1 $Environment first." }
$registry = $server.Split(".")[0]

switch ($Action) {
  "mirror" {
    $images = Get-Content (Join-Path $addons "images.txt") | Where-Object { $_.Trim() -and -not $_.Trim().StartsWith("#") }
    foreach ($source in $images) {
      $source = $source.Trim()
      $target = ($source -split "/", 2)[1]
      $previous = $ErrorActionPreference
      $ErrorActionPreference = "Continue"
      az acr import --name $registry --source $source --image $target --force --only-show-errors 2>&1 | Out-Null
      $code = $LASTEXITCODE
      $ErrorActionPreference = $previous
      if ($code -ne 0) { Stop-Script "could not import $source" }
      Write-Host "  $target"
    }
  }
  "install" {
    $context = (kubectl config current-context).Trim()
    if ($context -ne "aks-connect-$Environment") { Stop-Script "kubectl is on $context, not aks-connect-$Environment" }
    helm repo add argo https://argoproj.github.io/argo-helm --force-update | Out-Null
    helm repo add kyverno https://kyverno.github.io/kyverno --force-update | Out-Null
    helm repo add open-telemetry https://open-telemetry.github.io/opentelemetry-helm-charts --force-update | Out-Null
    helm repo update | Out-Null
    $images = @{
      "argocd"         = @("--set", "global.image.repository=$server/argoproj/argocd", "--set", "redis.image.repository=$server/library/redis")
      "kyverno"        = @("--set", "global.image.registry=$server")
      "otel-collector" = @("--set", "image.repository=$server/otel/opentelemetry-collector-contrib")
    }
    foreach ($c in $charts) {
      Write-Host "== $($c.name) $($c.version)" -ForegroundColor Cyan
      helm upgrade --install $c.name $c.chart --version $c.version --namespace $c.namespace --create-namespace `
        --values (Join-Path $addons $c.values) @($images[$c.name]) --wait --timeout 10m
      if ($LASTEXITCODE -ne 0) { Stop-Script "$($c.name) did not install" }
    }
  }
}
Write-Host "Done." -ForegroundColor Green
