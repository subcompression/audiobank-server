# Startet Audiobank. Im Browser: http://<Rechner>:8765
# Eigene Angaben (Kontakt, ListenBrainz, Konzerte) stehen in backend\.env.
$root = $PSScriptRoot
$env:Path = "$env:LOCALAPPDATA\Microsoft\WinGet\Links;" + $env:Path
$env:LMS_URL = "http://127.0.0.1:9000"
$env:DATA_DIR = Join-Path $root "data"
$env:DATABASE_URL = "sqlite+aiosqlite:///" + ($root -replace '\\', '/') + "/data/live2.db"
$env:BACKGROUND_ENABLED = "true"
$env:BACKGROUND_REVIEWS = "true"
$env:LIBRARY_SYNC_INTERVAL_S = "3600"
Set-Location (Join-Path $root "backend")
# Nach einem Absturz neu starten; Strg+C beendet den Server und die Schleife.
while ($true) {
    & (Join-Path $root ".venv\Scripts\python.exe") -m uvicorn app.main:app --host 0.0.0.0 --port 8765
    $code = $LASTEXITCODE
    if ($code -eq 0) { break }
    Write-Host ("{0:yyyy-MM-dd HH:mm:ss} Server beendet mit Code 0x{1:X8} - Neustart in 3 s" -f (Get-Date), $code)
    Start-Sleep 3
}
