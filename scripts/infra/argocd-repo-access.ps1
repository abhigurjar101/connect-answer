<#
.SYNOPSIS
  Gives Argo CD read access to the Azure DevOps repository with a personal access token.
  Run it yourself: it asks for the token without echoing it, and the token goes straight into
  the cluster as a Kubernetes secret. Nothing is printed or written to disk.

.DESCRIPTION
  Create the token first: Azure DevOps > User settings > Personal access tokens > New token,
  organization dpat1411, scope Code > Read only, an expiry you will remember to renew.
  Run again with a new token to replace it.

.EXAMPLE
  powershell -File scripts/infra/argocd-repo-access.ps1 dev
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true, Position = 0)]
  [ValidateSet("dev", "stage", "prod")]
  [string]$Environment
)

$ErrorActionPreference = "Stop"
foreach ($dir in (Join-Path $env:ProgramFiles "Microsoft SDKs\Azure\CLI2\wbin"), (Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links")) {
  if (Test-Path $dir) { $env:Path = "$dir;$env:Path" }
}
$repo = "https://dev.azure.com/dpat1411/Connect%20Answer%20AI/_git/Connect%20Answer%20AI"

$context = (kubectl config current-context).Trim()
if ($context -ne "aks-connect-$Environment") { throw "kubectl is on $context, not aks-connect-$Environment" }

$secure = Read-Host -AsSecureString "Azure DevOps token (Code: Read)"
$pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
try {
  $token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
  if (-not $token) { throw "no token entered" }
  $manifest = @"
apiVersion: v1
kind: Secret
metadata:
  name: repo-connect-answer
  namespace: argocd
  labels:
    argocd.argoproj.io/secret-type: repository
type: Opaque
stringData:
  type: git
  url: $repo
  username: argocd
  password: $token
"@
  # Through stdin, so the token is never on a command line.
  $manifest | kubectl apply -f - | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "kubectl apply failed" }
} finally {
  [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
  Remove-Variable token, manifest -ErrorAction SilentlyContinue
}
Write-Host "Argo CD can now read the repository." -ForegroundColor Green
