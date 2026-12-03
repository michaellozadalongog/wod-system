# West Oahu Digital — install on a business owner's Windows 10/11 laptop.
# Open PowerShell AS ADMINISTRATOR (Start → type PowerShell → right-click → Run as administrator) and paste:
#   irm https://raw.githubusercontent.com/michaellozadalongog/wod-system/main/install-windows.ps1 | iex
$ErrorActionPreference = "Stop"
$Repo = "https://raw.githubusercontent.com/michaellozadalongog/wod-system/main"
$Dir  = Join-Path $env:USERPROFILE "WOD"
Write-Host "== West Oahu Digital installer (Windows) ==" -ForegroundColor Cyan

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) { Write-Host "Please run PowerShell as Administrator and try again." -ForegroundColor Red; return }

# 1. Docker Desktop (needs WSL2; Windows may ask to restart once)
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
  Write-Host "Installing WSL2 and Docker Desktop (this can take 10 minutes)..."
  wsl --install --no-distribution 2>$null
  winget install -e --id Docker.DockerDesktop --accept-source-agreements --accept-package-agreements
  Write-Host "`nRestart the computer, open Docker Desktop once (accept the terms), then run this installer again." -ForegroundColor Yellow
  return
}
$dd = Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"
if (Test-Path $dd) { Start-Process $dd -ErrorAction SilentlyContinue }
Write-Host -NoNewline "Waiting for Docker to start"
for ($i = 0; $i -lt 60; $i++) { docker info *> $null; if ($LASTEXITCODE -eq 0) { break }; Write-Host -NoNewline "."; Start-Sleep 3 }
Write-Host ""
docker info *> $null
if ($LASTEXITCODE -ne 0) { Write-Host "Docker didn't start. Open Docker Desktop, accept the terms, then run this again." -ForegroundColor Red; return }

# 2. Files
New-Item -ItemType Directory -Force -Path (Join-Path $Dir "data") | Out-Null
Set-Location $Dir
Invoke-WebRequest "$Repo/docker-compose.yml" -OutFile "docker-compose.yml" -UseBasicParsing
if (-not (Test-Path ".env")) { Invoke-WebRequest "$Repo/.env.example" -OutFile ".env" -UseBasicParsing }

$envText = Get-Content ".env" -Raw
function Ask($key, $question) {
  $script:envText = $script:envText -replace "`r`n", "`n"
  $cur = ([regex]::Match($script:envText, "(?m)^$key=(.*)$")).Groups[1].Value
  $val = Read-Host "$question [$cur]"
  if ([string]::IsNullOrWhiteSpace($val)) { $val = $cur }
  $script:envText = [regex]::Replace($script:envText, "(?m)^$key=.*$", { param($m) "$key=$val" })
}
Ask "BUSINESS_NAME" "Business name"
Ask "BUSINESS_INDUSTRY" "Industry"
Ask "BUSINESS_CITY" "Town"
Ask "BUSINESS_PHONE" "Business phone"
Ask "SITE_ID" "Short site ID (no spaces)"
Ask "AWS_ACCESS_KEY_ID" "AWS access key (Bedrock-only IAM user)"
Ask "AWS_SECRET_ACCESS_KEY" "AWS secret key"
Ask "GEMINI_API_KEY" "Gemini API key for Veo/images (blank to skip)"
Ask "TUNNEL_TOKEN" "Cloudflare Tunnel token (blank to skip)"
foreach ($k in "ADMIN_TOKEN", "CREW_SECRET") {
  if ($envText -match "(?m)^$k=\s*$") {
    $bytes = New-Object byte[] 24; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $hex = ($bytes | ForEach-Object { $_.ToString("x2") }) -join ""
    $envText = [regex]::Replace($envText, "(?m)^$k=.*$", "$k=$hex")
  }
}
[IO.File]::WriteAllText((Join-Path $Dir ".env"), $envText, (New-Object Text.UTF8Encoding $false))
icacls ".env" /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null

# 3. Start (restart: unless-stopped brings it back whenever Docker starts)
docker compose pull
if ($envText -match "(?m)^TUNNEL_TOKEN=.+") { docker compose --profile tunnel up -d } else { docker compose up -d }

# 4. Nightly auto-update at 3:00am
$action  = New-ScheduledTaskAction -Execute "powershell.exe" -WorkingDirectory $Dir `
  -Argument "-NoProfile -WindowStyle Hidden -Command `"docker compose pull app scheduler; docker compose up -d app scheduler; docker image prune -f`""
$trigger = New-ScheduledTaskTrigger -Daily -At 3am
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun
Register-ScheduledTask -TaskName "WOD nightly update" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null

# 5. Keep it awake when plugged in, start Docker at login, desktop shortcut
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
$startup = [Environment]::GetFolderPath("Startup")
if (Test-Path $dd) {
  $ws = New-Object -ComObject WScript.Shell
  $lnk = $ws.CreateShortcut((Join-Path $startup "Docker Desktop.lnk")); $lnk.TargetPath = $dd; $lnk.Save()
}
Set-Content -Path (Join-Path ([Environment]::GetFolderPath("Desktop")) "WOD Dashboard.url") -Value "[InternetShortcut]`r`nURL=http://localhost:8000"

$ip = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.InterfaceAlias -notmatch "Loopback|vEthernet|WSL" -and $_.PrefixOrigin -ne "WellKnown" } | Select-Object -First 1).IPAddress
$token = ([regex]::Match($envText, "(?m)^ADMIN_TOKEN=(.*)$")).Groups[1].Value
Write-Host "`n== Done ==" -ForegroundColor Green
Write-Host "Dashboard:   http://localhost:8000  (shortcut on the Desktop)"
Write-Host "Crew app:    http://$($ip):8000/crew  (phones on the same Wi-Fi; allow Docker through the firewall if Windows asks)"
Write-Host "Admin token: $token"
Write-Host "`nIMPORTANT: keep the laptop plugged in and don't close the lid (or set 'When I close the lid: Do nothing' in Power settings)." -ForegroundColor Yellow
Write-Host "If it sleeps, booking/chat/payments go offline for customers."
Start-Process "http://localhost:8000"
