$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

function Test-PortOpen {
    param([string]$HostName, [int]$Port)
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $client.BeginConnect($HostName, $Port, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne(500, $false)
        if ($ok -and $client.Connected) {
            $client.EndConnect($iar)
            return $true
        }
        return $false
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

if (-not (Test-PortOpen -HostName "127.0.0.1" -Port 5432)) {
    Write-Host "Starting PostgreSQL (127.0.0.1:5432)..."
    & (Join-Path $root "infra\postgres\start_postgres.ps1")
} else {
    Write-Host "PostgreSQL already listening on 127.0.0.1:5432."
}

Write-Host "Running model warmup & readiness check..."
& (Join-Path $root "scripts\warmup.ps1")

if (-not (Test-PortOpen -HostName "127.0.0.1" -Port 8000)) {
    Write-Host "Starting FastAPI backend (127.0.0.1:8000)..."
    Start-Process -FilePath "D:\sarathi-cache\envs\sarathi-rag\python.exe" `
        -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000" `
        -WorkingDirectory (Join-Path $root "backend") `
        -WindowStyle Normal
} else {
    Write-Host "FastAPI backend already listening on 127.0.0.1:8000."
}

if (-not (Test-PortOpen -HostName "127.0.0.1" -Port 5173)) {
    Write-Host "Starting Vite frontend (127.0.0.1:5173)..."
    Start-Process -FilePath "cmd.exe" `
        -ArgumentList "/c", "npm run dev" `
        -WorkingDirectory (Join-Path $root "frontend") `
        -WindowStyle Normal
} else {
    Write-Host "Vite frontend already listening on 127.0.0.1:5173."
}

Write-Host ""
Write-Host "Sarathi RAG Demo is ready:"
Write-Host "  Frontend UI:    http://127.0.0.1:5173"
Write-Host "  Backend Docs:   http://127.0.0.1:8000/docs"
Write-Host "  Readiness JSON: http://127.0.0.1:8000/health/ready"
