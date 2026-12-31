# KRTime local stack: API (:8010) + Admin UI (:3200) + Cloudflare tunnel
# Usage: powershell -ExecutionPolicy Bypass -File scripts\dev-up.ps1
# Note: :3010 is often blocked by Windows excluded port ranges — UI uses :3200.

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Api = Join-Path $Root "krtime-api"
$Ui = Join-Path $Root "krtime-admin-ui"
$Py = Join-Path $Api ".venv\Scripts\python.exe"
$NodeBin = "C:\Program Files\nodejs"
$Cloudflared = "C:\Program Files (x86)\cloudflared\cloudflared.exe"
$TunnelConfig = Join-Path $env:USERPROFILE ".cloudflared\config-krtime-attendance.yml"

$env:Path = "$NodeBin;C:\Program Files\Java\jdk-17\bin;$env:LOCALAPPDATA\Android\Sdk\platform-tools;$env:Path"

function Test-Port([int]$Port) {
  try {
    $c = New-Object System.Net.Sockets.TcpClient
    $c.Connect("127.0.0.1", $Port)
    $c.Close()
    return $true
  } catch { return $false }
}

if (-not (Test-Path $Py)) { throw "API venv missing: $Py" }

if (-not (Test-Port 8010)) {
  Write-Host "Starting API on :8010…"
  Start-Process -FilePath $Py -ArgumentList "-m","uvicorn","app.main:app","--reload","--host","0.0.0.0","--port","8010" -WorkingDirectory $Api -WindowStyle Minimized
} else {
  Write-Host "API already on :8010"
}

if (-not (Test-Port 3200)) {
  Write-Host "Starting Admin UI on :3200…"
  Start-Process -FilePath (Join-Path $NodeBin "npm.cmd") -ArgumentList "run","dev" -WorkingDirectory $Ui -WindowStyle Minimized
} else {
  Write-Host "UI already on :3200"
}

if (Test-Path $Cloudflared) {
  $cf = Get-Process cloudflared -ErrorAction SilentlyContinue
  if (-not $cf) {
    Write-Host "Starting Cloudflare tunnel (http2)…"
    Start-Process -FilePath $Cloudflared -ArgumentList "tunnel","--protocol","http2","--config",$TunnelConfig,"run" -WindowStyle Minimized
  } else {
    Write-Host "cloudflared already running"
  }
} else {
  Write-Host "cloudflared not found — phone must reach API another way"
}

Write-Host ""
Write-Host "Admin UI:  http://localhost:3200"
Write-Host "API docs:  http://127.0.0.1:8010/docs"
Write-Host "Public API: https://api-attendance.krwebsolution.com"
Write-Host "Worker:    cd krtime-api; .\.venv\Scripts\python.exe -m arq app.workers.runner.WorkerSettings"
