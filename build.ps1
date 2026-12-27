# Baut die Oberfläche aus dem aktuellen Git-Stand neu (nach jeder Änderung und nach jedem Zurücksetzen).
# Der Server muss dafür nicht neu starten. Offene Fenster laden den neuen Stand beim nächsten
# Seitenwechsel oder wenn die App wieder in den Vordergrund kommt.
$ErrorActionPreference = "Stop"
Push-Location (Join-Path $PSScriptRoot "frontend")
try {
    if (-not (Test-Path "node_modules")) { npm ci }
    npm run build
    if ($LASTEXITCODE -ne 0) { throw "Der Bau ist fehlgeschlagen. Die Meldung steht oben." }
    Write-Host "Fertig. Audiobank zeigt jetzt den Stand $(git rev-parse --short HEAD)."
} finally {
    Pop-Location
}
