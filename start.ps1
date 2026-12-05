Set-Location $PSScriptRoot
Write-Host "Starting QT Console BFF ..." -ForegroundColor Cyan
Write-Host "Open http://127.0.0.1:8000/" -ForegroundColor Green
python -m server.main
