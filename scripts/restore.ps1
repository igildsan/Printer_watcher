param(
    [Parameter(Mandatory = $true)]
    [string]$Backup
)

$ErrorActionPreference = "Stop"
$resolvedBackup = (Resolve-Path -LiteralPath $Backup).Path
docker compose stop printer-watcher
if ($LASTEXITCODE -ne 0) { throw "Could not stop printer-watcher" }
$containerIds = @(docker compose ps --all --quiet printer-watcher)
if ($LASTEXITCODE -ne 0 -or $containerIds.Count -eq 0) {
    docker compose start printer-watcher
    throw "Could not find the stopped printer-watcher container"
}
$containerId = $containerIds[0].Trim()
docker cp $resolvedBackup "${containerId}:/data/printer-watcher.restore.db"
if ($LASTEXITCODE -ne 0) { throw "Could not copy restore file" }
docker compose run --rm --no-deps --entrypoint python printer-watcher -c "import os,sqlite3; p='/data/printer-watcher.restore.db'; c=sqlite3.connect(p); assert c.execute('PRAGMA integrity_check').fetchone()[0]=='ok'; c.close(); os.replace(p,'/data/printer-watcher.db')"
if ($LASTEXITCODE -ne 0) {
    docker compose start printer-watcher
    throw "Backup integrity check failed; the previous database is still in place"
}
docker compose up -d printer-watcher
if ($LASTEXITCODE -ne 0) { throw "Could not start printer-watcher" }
Write-Output "Restore completed from $resolvedBackup"
