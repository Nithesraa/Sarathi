param(
    [string]$PgBin = "D:\sarathi-cache\envs\sarathi-db\Library\bin",
    [string]$PgData = "D:\sarathi-cache\pgdata"
)

$ErrorActionPreference = "Stop"
$pgCtl = Join-Path $PgBin "pg_ctl.exe"

if (-not (Test-Path (Join-Path $PgData "PG_VERSION"))) {
    Write-Host "No PostgreSQL cluster at $PgData"
    exit 0
}

& $pgCtl -D $PgData status | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host "PostgreSQL is not running"
    exit 0
}

& $pgCtl -D $PgData -m fast -w stop
if ($LASTEXITCODE -ne 0) {
    throw "Failed to stop PostgreSQL cleanly (exit code $LASTEXITCODE)"
}
Write-Host "PostgreSQL stopped"
