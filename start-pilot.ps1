# Temporary public link for a pilot test. Made-up data only. Run in PowerShell from this folder:
#     .\start-pilot.ps1
# It starts the portal with its own empty pilot data, opens a Cloudflare quick tunnel, and prints the link to share.
# Close the window (or press Ctrl+C) to switch the link off. The link changes every time.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }
if (-not (Get-Command cloudflared -ErrorAction SilentlyContinue)) {
    Write-Host "cloudflared is not installed. Install it once with:  winget install --id Cloudflare.cloudflared" -ForegroundColor Yellow
    Write-Host "Then close this window, open a new PowerShell, and run .\start-pilot.ps1 again."
    exit 1
}

# Pilot data lives in its own folder and never touches the real database (the cloud database is switched off here).
$env:PORTAL_DATA = Join-Path $PSScriptRoot "instance-pilot"
$env:PORTAL_DATABASE_URL = ""
$env:DATABASE_URL = ""
$env:PORT = "5000"
if (-not (Test-Path (Join-Path $env:PORTAL_DATA "portal.db"))) {
    Write-Host "First run: make the pilot admin account (use a made-up email)." -ForegroundColor Cyan
    & $py -m flask --app app create-admin
}

$log = Join-Path $env:TEMP "dorsu-tunnel.log"
Remove-Item $log -ErrorAction SilentlyContinue
$tunnel = Start-Process cloudflared -ArgumentList "tunnel --no-autoupdate --url http://127.0.0.1:5000" `
    -RedirectStandardError $log -WindowStyle Hidden -PassThru
try {
    $url = $null
    for ($i = 0; $i -lt 40 -and -not $url; $i++) {
        Start-Sleep -Milliseconds 500
        if (Test-Path $log) {
            $m = Select-String -Path $log -Pattern "https://[a-z0-9-]+\.trycloudflare\.com" | Select-Object -First 1
            if ($m) { $url = $m.Matches[0].Value }
        }
    }
    if (-not $url) { throw "No tunnel address appeared. Check your internet, then try again. Log: $log" }
    $env:PORTAL_BASE_URL = $url
    $env:PORTAL_HTTPS = "1"
    $env:PORTAL_PROXY = "1"
    Write-Host ""
    Write-Host "PILOT LINK (share this):  $url" -ForegroundColor Green
    Write-Host "Testers must use made-up names, IDs and health details only. Press Ctrl+C here to switch it off."
    Write-Host ""
    & $py app.py
}
finally {
    if ($tunnel -and -not $tunnel.HasExited) { Stop-Process -Id $tunnel.Id -Force }
}
