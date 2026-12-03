#!/usr/bin/env bash
# West Oahu Digital — one-command install on a business's box (Ubuntu/Debian mini PC or Raspberry Pi 5, 64-bit).
#   curl -fsSL https://raw.githubusercontent.com/michaellozadalongog/wod-system/main/install.sh | sudo bash
set -euo pipefail
DIR=/opt/wod
REPO=https://raw.githubusercontent.com/michaellozadalongog/wod-system/main

[ "$(id -u)" = 0 ] || { echo "Run with sudo"; exit 1; }
echo "== West Oahu Digital installer =="

if ! command -v docker >/dev/null; then
  echo "Installing Docker..."
  curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker

mkdir -p "$DIR/data"
cd "$DIR"
curl -fsSL "$REPO/docker-compose.yml" -o docker-compose.yml
curl -fsSL "$REPO/tv-kiosk.sh" -o tv-kiosk.sh && chmod +x tv-kiosk.sh
[ -f .env ] || curl -fsSL "$REPO/.env.example" -o .env
chown -R 1000:1000 "$DIR/data"
chmod 600 .env

ask() {  # ask KEY "Question"
  local cur; cur=$(grep -E "^$1=" .env | cut -d= -f2- || true)
  read -r -p "$2 [${cur}]: " val < /dev/tty || true
  val=${val:-$cur}
  sed -i "s|^$1=.*|$1=${val//|/\\|}|" .env
}
ask BUSINESS_NAME "Business name"
ask BUSINESS_INDUSTRY "Industry"
ask BUSINESS_CITY "Town"
ask BUSINESS_PHONE "Business phone"
ask SITE_ID "Short site ID (no spaces)"
ask AWS_ACCESS_KEY_ID "AWS access key (Bedrock-only IAM user)"
ask AWS_SECRET_ACCESS_KEY "AWS secret key"
ask BACKUP_BUCKET "S3 backup bucket (blank to skip)"
ask TUNNEL_TOKEN "Cloudflare Tunnel token (blank to skip)"

for k in ADMIN_TOKEN CREW_SECRET; do
  grep -qE "^$k=.+" .env || sed -i "s|^$k=.*|$k=$(openssl rand -hex 24)|" .env
done

docker compose pull
if grep -qE "^TUNNEL_TOKEN=.+" .env; then
  docker compose --profile box --profile tunnel up -d
else
  docker compose --profile box up -d
fi

IP=$(hostname -I | awk '{print $1}')
echo
echo "== Done =="
echo "Dashboard (on this Wi-Fi):  http://$IP:${LAN_PORT:-8000}"
echo "Crew app:                   http://$IP:${LAN_PORT:-8000}/crew"
echo "Admin token:                $(grep ^ADMIN_TOKEN= .env | cut -d= -f2)"
echo "Save the admin token in your password manager. It's also in $DIR/.env"
echo "TV plugged in? Copy the Shop TV link from Dashboard → Screens, then run:"
echo "  sudo bash $DIR/tv-kiosk.sh \"http://localhost:8000/tv/<token>?mode=shop\""
