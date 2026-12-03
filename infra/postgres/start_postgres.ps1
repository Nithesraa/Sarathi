param(
    [string]$PgBin = "D:\sarathi-cache\envs\sarathi-db\Library\bin",
    [string]$PgData = "D:\sarathi-cache\pgdata",
    [string]$LogFile = "D:\sarathi-cache\pgdata\postgres.log"
)

$ErrorActionPreference = "Stop"
$pgCtl = Join-Path $PgBin "pg_ctl.exe"

if (-not (Test-Path (Join-Path $PgData "PG_VERSION"))) {
    throw "PostgreSQL cluster is not initialized at $PgData"
}

& $pgCtl -D $PgData status | Out-Null
if ($LASTEXITCODE -eq 0) {
    Write-Host "PostgreSQL is already running on $PgData"
    exit 0
}

& $pgCtl -D $PgData -l $LogFile -w start
if ($LASTEXITCODE -ne 0) {
    throw "Failed to start PostgreSQL (exit code $LASTEXITCODE)"
}
Write-Host "PostgreSQL started on 127.0.0.1:5432"
