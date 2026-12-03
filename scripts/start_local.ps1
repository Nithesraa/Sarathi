$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

Write-Host "Starting PostgreSQL (127.0.0.1:5432)..."
& (Join-Path $root "infra\postgres\start_postgres.ps1")

Write-Host "Starting FastAPI backend (127.0.0.1:8000)..."
Start-Process -FilePath "D:\sarathi-cache\envs\sarathi-rag\python.exe" `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000" `
    -WorkingDirectory (Join-Path $root "backend") `
    -WindowStyle Normal

Write-Host "Starting Vite frontend (127.0.0.1:5173)..."
Start-Process -FilePath "cmd.exe" `
    -ArgumentList "/c", "npm run dev" `
    -WorkingDirectory (Join-Path $root "frontend") `
    -WindowStyle Normal

Write-Host "Local services launched:"
Write-Host "  Frontend: http://127.0.0.1:5173"
Write-Host "  Backend:  http://127.0.0.1:8000/docs"
