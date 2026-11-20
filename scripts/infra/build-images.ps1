<#
.SYNOPSIS
  Builds images with ACR Tasks (az acr build) from this checkout and prints each digest.

.DESCRIPTION
  The registry accepts only private traffic and the operator's address, so Microsoft-hosted
  pipeline agents cannot push to it. ACR Tasks builds inside Azure (a trusted service) from a
  source upload of `git archive` of the commit, so nothing outside git is uploaded. Images are tagged with
  the commit and are not signed (no signing key exists yet; see the review notes).

  Run from a clean, pushed commit so the tag names code that exists in the repository.

.EXAMPLE
  powershell -File scripts/infra/build-images.ps1 dev api bff scheduler
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true, Position = 0)]
  [ValidateSet("dev", "stage", "prod")]
  [string]$Environment,
  [Parameter(Mandatory = $true, Position = 1, ValueFromRemainingArguments = $true)]
  [ValidateSet("api", "bff", "continuous-worker", "scheduler", "workflow-worker", "intelligence", "marketing-web", "admin-web", "main-web")]
  [string[]]$Images
)

$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$module = Join-Path $root "infrastructure\providers\azure"
$wbin = Join-Path $env:ProgramFiles "Microsoft SDKs\Azure\CLI2\wbin"
if (Test-Path $wbin) { $env:Path = "$wbin;$env:Path" }
$py = Join-Path $env:ProgramFiles "Microsoft SDKs\Azure\CLI2\python.exe"

Push-Location $root
try {
  if (git status --porcelain) { throw "the checkout has uncommitted changes; commit and push first" }
  $sha = (git rev-parse HEAD).Trim()
  $server = (& tofu "-chdir=$module" output -raw acr_login_server).Trim()
  $registry = $server.Split(".")[0]
  $base = @{}
  Get-Content "infrastructure/docker/base-images.env" | ForEach-Object {
    if ($_ -match '^\s*([A-Z_]+)=(.+)$') { $base[$Matches[1]] = $Matches[2].Trim() }
  }
  $time = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
  # Build from an export of the commit, not the working folder: the upload then holds exactly
  # what is in git, never an untracked or ignored local file.
  $source = Join-Path ([System.IO.Path]::GetTempPath()) ("connect-build-" + $sha.Substring(0, 12))
  if (Test-Path $source) { Remove-Item -Recurse -Force $source }
  New-Item -ItemType Directory -Path $source | Out-Null
  $archive = "$source.tar"
  git archive --format=tar -o $archive $sha
  if ($LASTEXITCODE -ne 0) { throw "git archive failed" }
  tar -xf $archive -C $source
  if ($LASTEXITCODE -ne 0) { throw "could not unpack the commit" }
  Remove-Item -Force $archive
  Set-Location $source
  foreach ($image in $Images) {
    Write-Host "== connect-$image" -ForegroundColor Cyan
    # The Python CLI directly: az.cmd mangles build arguments that hold '@' or '&'.
    & $py -IBm azure.cli acr build --registry $registry --image "connect-${image}:$sha" `
      --file "infrastructure/docker/$image.Dockerfile" `
      --build-arg "PYTHON_BASE=$($base.PYTHON_BASE)" --build-arg "UV_IMAGE=$($base.UV_IMAGE)" `
      --build-arg "NODE_BASE=$($base.NODE_BASE)" --build-arg "NGINX_BASE=$($base.NGINX_BASE)" `
      --build-arg "GIT_SHA=$sha" --build-arg "BUILD_TIME=$time" `
      --no-logs --only-show-errors . | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "connect-$image did not build; see the run in the registry's Tasks > Runs" }
    $digest = (& $py -IBm azure.cli acr repository show --name $registry --image "connect-${image}:$sha" --query digest -o tsv).Trim()
    Write-Host "connect-$image=$digest"
  }
} finally {
  Pop-Location
  if ($source -and (Test-Path $source)) { Remove-Item -Recurse -Force $source -ErrorAction SilentlyContinue }
}
