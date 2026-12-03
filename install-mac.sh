#!/usr/bin/env bash
# West Oahu Digital — install on a business owner's Mac.
#   Open Terminal and paste:
#   curl -fsSL https://raw.githubusercontent.com/michaellozadalongog/wod-system/main/install-mac.sh | bash
set -euo pipefail
REPO=https://raw.githubusercontent.com/michaellozadalongog/wod-system/main
DIR="$HOME/WOD"
echo "== West Oahu Digital installer (Mac) =="

# 1. Docker Desktop
if ! command -v docker >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1; then
    echo "Installing Docker Desktop with Homebrew..."
    brew install --cask docker
  else
    echo "Docker Desktop isn't installed."
    echo "Download it from https://www.docker.com/products/docker-desktop/ (Apple chip or Intel chip),"
    echo "open it once, then run this installer again."
    open "https://www.docker.com/products/docker-desktop/" || true
    exit 1
  fi
fi
open -a Docker || true
printf "Waiting for Docker to start"
for _ in $(seq 1 60); do docker info >/dev/null 2>&1 && break; printf "."; sleep 3; done; echo
docker info >/dev/null 2>&1 || { echo "Docker didn't start. Open Docker Desktop, accept the terms, then run this again."; exit 1; }

# 2. Files
mkdir -p "$DIR/data"
cd "$DIR"
curl -fsSL "$REPO/docker-compose.yml" -o docker-compose.yml
[ -f .env ] || curl -fsSL "$REPO/.env.example" -o .env
chmod 600 .env

ask() {
  local cur val; cur=$(grep -E "^$1=" .env | cut -d= -f2- || true)
  read -r -p "$2 [${cur}]: " val < /dev/tty || true
  val=${val:-$cur}
  /usr/bin/sed -i '' "s|^$1=.*|$1=${val//|/\\|}|" .env
}
ask BUSINESS_NAME "Business name"
ask BUSINESS_INDUSTRY "Industry"
ask BUSINESS_CITY "Town"
ask BUSINESS_PHONE "Business phone"
ask SITE_ID "Short site ID (no spaces)"
ask AWS_ACCESS_KEY_ID "AWS access key (Bedrock-only IAM user)"
ask AWS_SECRET_ACCESS_KEY "AWS secret key"
ask GEMINI_API_KEY "Gemini API key for Veo/images (blank to skip)"
ask TUNNEL_TOKEN "Cloudflare Tunnel token (blank to skip)"
for k in ADMIN_TOKEN CREW_SECRET; do
  grep -qE "^$k=.+" .env || /usr/bin/sed -i '' "s|^$k=.*|$k=$(openssl rand -hex 24)|" .env
done

# 3. Start (restart: unless-stopped brings it back whenever Docker starts)
docker compose pull
if grep -qE "^TUNNEL_TOKEN=.+" .env; then docker compose --profile tunnel up -d; else docker compose up -d; fi

# 4. Nightly auto-update at 3:00am + start Docker at login
PLIST="$HOME/Library/LaunchAgents/com.westoahudigital.update.plist"
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.westoahudigital.update</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>-lc</string>
    <string>cd "$DIR" &amp;&amp; docker compose pull app scheduler &amp;&amp; docker compose up -d app scheduler &amp;&amp; docker image prune -f</string></array>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>3</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardOutPath</key><string>$DIR/update.log</string><key>StandardErrorPath</key><string>$DIR/update.log</string>
</dict></plist>
EOF
launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"
osascript -e 'tell application "System Events" to make login item at end with properties {path:"/Applications/Docker.app", hidden:true}' >/dev/null 2>&1 || true

# 5. Desktop shortcut
cat > "$HOME/Desktop/WOD Dashboard.webloc" <<EOF
<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>URL</key><string>http://localhost:8000</string></dict></plist>
EOF

echo
echo "== Done =="
echo "Dashboard:   http://localhost:8000  (shortcut on the Desktop)"
echo "Crew app:    http://$(ipconfig getifaddr en0 2>/dev/null || echo this-mac-ip):8000/crew  (phones on the same Wi-Fi)"
echo "Admin token: $(grep ^ADMIN_TOKEN= .env | cut -d= -f2)"
echo
echo "IMPORTANT, so customers can always book and chat:"
echo "  System Settings → Battery/Energy → turn ON 'Prevent automatic sleeping when the display is off' (when plugged in)."
echo "  Keep the Mac plugged in. If the lid is closed or it sleeps, booking/chat/payments go offline."
open "http://localhost:8000" || true
