<#
.SYNOPSIS
  Prints what this terminal and uv see of the project's Python environment. Changes nothing.
#>
$ErrorActionPreference = "Continue"
$uv = Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links\uv.exe"
$python = Join-Path (Get-Location) ".venv\Scripts\python.exe"

"PowerShell      : $($PSVersionTable.PSVersion)  64-bit process: $([Environment]::Is64BitProcess)"
"User            : $([Security.Principal.WindowsIdentity]::GetCurrent().Name)"
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
"Elevated        : $admin"
"Location        : $(Get-Location)"
"Process cwd     : $([Environment]::CurrentDirectory)"
"APPDATA         : $env:APPDATA"
"LOCALAPPDATA    : $env:LOCALAPPDATA"
"Relevant env    : " + ((Get-ChildItem Env: | Where-Object { $_.Name -match '^(UV_|VIRTUAL_ENV|PYTHON|CONDA|PIP_)' } | ForEach-Object { "$($_.Name)=$($_.Value)" }) -join '; ')
"venv python     : exists=$(Test-Path $python)"
if (Test-Path ".venv\pyvenv.cfg") {
    $venvHome = (Get-Content ".venv\pyvenv.cfg" | Where-Object { $_ -like 'home = *' }) -replace '^home = ', ''
    "pyvenv home     : $venvHome  exists=$(Test-Path $venvHome)"
    "home python.exe : exists=$(Test-Path (Join-Path $venvHome 'python.exe'))"
}
"uv              : $uv  exists=$(Test-Path $uv)"
"uv version      : $(& $uv --version)"
"uv python find  : $(& $uv python find 2>&1)"
"venv python -V  : $(& $python -V 2>&1)"
