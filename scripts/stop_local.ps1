$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

foreach ($port in @(5173, 8000)) {
    $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    foreach ($c in $conns) {
        if ($c.OwningProcess -gt 0) {
            Write-Host "Stopping process $($c.OwningProcess) on port $port..."
            Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue
        }
    }
}

Write-Host "Stopping local PostgreSQL..."
& (Join-Path $root "infra\postgres\stop_postgres.ps1")
Write-Host "All local Sarathi services stopped cleanly."
