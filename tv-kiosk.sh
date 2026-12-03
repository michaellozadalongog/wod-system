#!/usr/bin/env bash
# West Oahu Digital — make the box boot straight into the TV screen (full screen, no keyboard needed).
# Ubuntu Server / Debian on the mini PC, plugged into a TV by HDMI. Run after install.sh:
#   sudo bash /opt/wod/tv-kiosk.sh "http://localhost:8000/tv/<private-token>?mode=shop"
# (Copy the Shop TV or Staff board link from the dashboard → Screens. Use localhost so it works offline.)
# To turn it off later:  sudo systemctl disable --now wod-tv
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run with sudo"; exit 1; }
URL="${1:-}"
if [ -z "$URL" ]; then read -r -p "Paste the TV link from the dashboard (Screens tab): " URL < /dev/tty; fi
case "$URL" in http://localhost:*|http://127.0.0.1:*|https://*) ;; *) echo "That doesn't look like a TV link"; exit 1;; esac

echo "Installing the kiosk display (cage + Chromium)..."
apt-get update -qq
apt-get install -y -qq cage fonts-noto-color-emoji >/dev/null
command -v chromium >/dev/null 2>&1 || snap install chromium

id wodtv >/dev/null 2>&1 || useradd -m -s /bin/bash wodtv
usermod -aG video,render,input,audio wodtv
UIDN=$(id -u wodtv)

cat > /etc/systemd/system/wod-tv.service <<EOF
[Unit]
Description=West Oahu Digital TV screen
After=systemd-user-sessions.service network-online.target docker.service
Wants=network-online.target
Conflicts=getty@tty1.service

[Service]
User=wodtv
PAMName=login
TTYPath=/dev/tty1
TTYReset=yes
TTYVHangup=yes
TTYVTDisallocate=yes
StandardInput=tty-fail
UtmpIdentifier=tty1
UtmpMode=user
Environment=XDG_RUNTIME_DIR=/run/user/${UIDN}
ExecStartPre=/bin/sh -c 'for i in \$(seq 1 60); do curl -fs http://localhost:8000/healthz >/dev/null && exit 0; sleep 2; done; exit 0'
ExecStart=/usr/bin/cage -s -- /snap/bin/chromium --kiosk --noerrdialogs --disable-infobars --no-first-run \\
  --autoplay-policy=no-user-gesture-required --check-for-update-interval=31536000 --password-store=basic "${URL}"
Restart=always
RestartSec=5

[Install]
WantedBy=graphical.target multi-user.target
EOF

systemctl disable getty@tty1.service >/dev/null 2>&1 || true
loginctl enable-linger wodtv >/dev/null 2>&1 || true
systemctl daemon-reload
systemctl enable --now wod-tv.service

# Keep the screen from blanking
grep -q "consoleblank=0" /etc/default/grub 2>/dev/null || {
  sed -i 's/^GRUB_CMDLINE_LINUX_DEFAULT="\(.*\)"/GRUB_CMDLINE_LINUX_DEFAULT="\1 consoleblank=0"/' /etc/default/grub && update-grub >/dev/null 2>&1 || true; }

echo "Done. The TV should show the screen now and after every restart."
echo "Change the link later: sudo bash $0 \"<new link>\"   ·   Turn off: sudo systemctl disable --now wod-tv"
