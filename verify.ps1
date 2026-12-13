$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$venvPython = Join-Path $root 'backend\.venv\Scripts\python.exe'

if (-not (Test-Path $venvPython)) {
  Write-Host '[FAIL] backend\.venv not found. Create it with: cd backend; uv venv --python 3.11 .venv' -ForegroundColor Red
  exit 1
}

Write-Host '[1/3] Running backend ruff lint...' -ForegroundColor Cyan
& $venvPython -m ruff check (Join-Path $root 'backend')
if ($LASTEXITCODE -ne 0) {
  Write-Host '[FAIL] ruff check failed' -ForegroundColor Red
  exit $LASTEXITCODE
}

Write-Host '[2/3] Running backend pytest...' -ForegroundColor Cyan
& $venvPython -m pytest -q (Join-Path $root 'backend\tests')
if ($LASTEXITCODE -ne 0) {
  Write-Host '[FAIL] pytest failed' -ForegroundColor Red
  exit $LASTEXITCODE
}

$frontendDir = Join-Path $root 'frontend'
$frontendPkg = Join-Path $frontendDir 'package.json'
if (Test-Path $frontendPkg) {
  Write-Host '[3/3] Running frontend verify (typecheck, lint, test, build)...' -ForegroundColor Cyan
  Push-Location $frontendDir
  try {
    npm run verify
    $feCode = $LASTEXITCODE
  } finally {
    Pop-Location
  }
  if ($feCode -ne 0) {
    Write-Host '[FAIL] frontend verify failed' -ForegroundColor Red
    exit $feCode
  }
}

Write-Host '[ OK ] All VoiceDesk AI checks passed.' -ForegroundColor Green
exit 0
