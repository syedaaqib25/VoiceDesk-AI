<#
.SYNOPSIS
  Starts an ngrok HTTP/WebSocket tunnel for VoiceDesk AI backend port 8000.
.DESCRIPTION
  Reads optional NGROK_AUTHTOKEN, NGROK_DOMAIN, and PUBLIC_BASE_URL from backend/.env
  without echoing secrets. When a static domain is set, binds `--domain=<domain>` so
  your FreJun webhook URLs stay permanent across restarts.
#>
param(
  [int]$Port = 8000
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$envFile = Join-Path $projectRoot 'backend\.env'

function Resolve-NgrokPath {
  $cmd = Get-Command ngrok -ErrorAction SilentlyContinue
  if ($cmd) { return $cmd.Source }
  $wingetLink = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links\ngrok.exe'
  if (Test-Path $wingetLink) { return $wingetLink }
  return $null
}

$ngrokBin = Resolve-NgrokPath
if (-not $ngrokBin) {
  Write-Host '[FAIL] ngrok CLI not found. Install it with: winget install --id Ngrok.Ngrok -e' -ForegroundColor Red
  exit 1
}

$envValues = @{}
if (Test-Path $envFile) {
  foreach ($line in Get-Content $envFile) {
    $trimmed = $line.Trim()
    if (-not $trimmed -or $trimmed.StartsWith('#')) { continue }
    $idx = $trimmed.IndexOf('=')
    if ($idx -gt 0) {
      $k = $trimmed.Substring(0, $idx).Trim()
      $v = $trimmed.Substring($idx + 1).Trim()
      $envValues[$k] = $v
    }
  }
}

$token = $envValues['NGROK_AUTHTOKEN']
if ($token) {
  & $ngrokBin config add-authtoken $token | Out-Null
  if ($LASTEXITCODE -ne 0) {
    Write-Host '[FAIL] ngrok authtoken configuration failed.' -ForegroundColor Red
    exit $LASTEXITCODE
  }
}

$domain = $envValues['NGROK_DOMAIN']
if (-not $domain) {
  $pub = $envValues['PUBLIC_BASE_URL']
  if ($pub -and $pub -match '^https?://([^/:]+)') {
    $hostCandidate = $Matches[1]
    if ($hostCandidate -like '*.ngrok*' -and $hostCandidate -notlike 'localhost*') {
      $domain = $hostCandidate
    }
  }
}

if ($domain) {
  Write-Host "[OK] Starting persistent ngrok tunnel on https://$domain -> 127.0.0.1:$Port" -ForegroundColor Green
  & $ngrokBin http "--domain=$domain" "--log=stdout" $Port
} else {
  Write-Host "[WARN] No NGROK_DOMAIN configured in backend/.env; starting temporary ngrok tunnel -> 127.0.0.1:$Port" -ForegroundColor Yellow
  & $ngrokBin http "--log=stdout" $Port
}
