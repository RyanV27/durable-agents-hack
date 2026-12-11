# Dot-source this in PowerShell to keep all tooling inside the project folder:
#   . .\env.ps1
$P = $PSScriptRoot
$env:UV_CACHE_DIR          = "$P\.tools\uv-cache"
$env:UV_PYTHON_INSTALL_DIR = "$P\.tools\python"
$env:UV_PYTHON_PREFERENCE  = "only-managed"
$env:DAPR_INSTALL_DIR      = "$P\.tools\dapr-cli"
$env:DAPR_RUNTIME_PATH     = "$P\.tools\dapr-runtime"
$env:npm_config_cache      = "$P\.tools\npm-cache"
$add = "$P\.tools\uv\bin;$P\.tools\dapr-cli"
if (-not ($env:Path -split ';' -contains "$P\.tools\uv\bin")) { $env:Path = "$add;$env:Path" }
Write-Host "Project tools loaded: uv, dapr (runtime at $env:DAPR_RUNTIME_PATH)"
