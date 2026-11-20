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

  # The task `connect-build`, made once: a quick `az acr build` runs on shared agents the
  # firewall refuses, but a task with its own system-assigned identity is a trusted service.
  # The identity may push to this registry and nothing else.
  $task = "connect-build"
  $previous = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  $principal = (& $py -IBm azure.cli acr task show -n $task -r $registry --query identity.principalId -o tsv 2>$null)
  $ErrorActionPreference = $previous
  if (-not $principal) {
    Write-Host "creating the build task $task"
    $principal = (& $py -IBm azure.cli acr task create -n $task -r $registry -c /dev/null `
      -f infrastructure/docker/acr-build.yaml --assign-identity "[system]" `
      --commit-trigger-enabled false --base-image-trigger-enabled false --pull-request-trigger-enabled false `
      --query identity.principalId -o tsv --only-show-errors).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $principal) { throw "could not create the build task" }
    $acrId = (& $py -IBm azure.cli acr show -n $registry --query id -o tsv).Trim()
    & $py -IBm azure.cli role assignment create --assignee-object-id $principal --assignee-principal-type ServicePrincipal `
      --role AcrPush --scope $acrId --only-show-errors -o none
    if ($LASTEXITCODE -ne 0) { throw "could not give the build task AcrPush" }
    & $py -IBm azure.cli acr task credential add -n $task -r $registry --login-server $server --use-identity "[system]" --only-show-errors -o none
    if ($LASTEXITCODE -ne 0) { throw "could not set the build task's registry credential" }
    Write-Host "waiting a minute for the new role to reach the registry"
    Start-Sleep -Seconds 60
  }

  foreach ($image in $Images) {
    Write-Host "== connect-$image" -ForegroundColor Cyan
    # The Python CLI directly: az.cmd mangles values that hold '@' or '&'.
    & $py -IBm azure.cli acr task run -n $task -r $registry -c . -f infrastructure/docker/acr-build.yaml `
      --set "image=$image" --set "sha=$sha" --set "build_time=$time" `
      --set "python_base=$($base.PYTHON_BASE)" --set "uv_image=$($base.UV_IMAGE)" `
      --set "node_base=$($base.NODE_BASE)" --set "nginx_base=$($base.NGINX_BASE)" `
      --no-logs --only-show-errors | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "connect-$image did not build; see the run in the registry's Tasks > Runs" }
    $digest = (& $py -IBm azure.cli acr repository show --name $registry --image "connect-${image}:$sha" --query digest -o tsv).Trim()
    Write-Host "connect-$image=$digest"
  }
} finally {
  Pop-Location
  if ($source -and (Test-Path $source)) { Remove-Item -Recurse -Force $source -ErrorAction SilentlyContinue }
}
