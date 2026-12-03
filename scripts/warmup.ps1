$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
& "D:\sarathi-cache\envs\sarathi-rag\python.exe" (Join-Path $root "backend\scripts\warmup.py") @args
exit $LASTEXITCODE
