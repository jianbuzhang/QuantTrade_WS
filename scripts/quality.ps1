# Local quality gate (PowerShell). Run before committing.
$ErrorActionPreference = "Stop"

Write-Host "== ruff ==" -ForegroundColor Cyan
ruff check server tests scripts

Write-Host "== black ==" -ForegroundColor Cyan
black --check server tests scripts

Write-Host "== mypy ==" -ForegroundColor Cyan
mypy server

Write-Host "== pytest ==" -ForegroundColor Cyan
python -m pytest -q

Write-Host "Quality gate passed." -ForegroundColor Green
