param(
    [string]$Destination = ".\backups"
)

$ErrorActionPreference = "Stop"
$resolvedDestination = [System.IO.Path]::GetFullPath($Destination)
New-Item -ItemType Directory -Force -Path $resolvedDestination | Out-Null
$timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$backupPath = Join-Path $resolvedDestination "printer-watcher-$timestamp.db"
docker compose exec -T printer-watcher python -c "import sqlite3; src=sqlite3.connect('/data/printer-watcher.db'); dst=sqlite3.connect('/tmp/printer-watcher-backup.db'); src.backup(dst); dst.close(); src.close()"
if ($LASTEXITCODE -ne 0) { throw "SQLite online backup failed" }
docker compose cp printer-watcher:/tmp/printer-watcher-backup.db $backupPath
if ($LASTEXITCODE -ne 0) { throw "Could not copy database backup" }
Write-Output "Backup created at $backupPath"
