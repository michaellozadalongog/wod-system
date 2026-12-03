#!/usr/bin/env bash
# West Oahu Digital — hosted plan. Runs many client businesses on ONE box (your C4 SE),
# each fully separate (own database, files, logins), all reached through one Cloudflare Tunnel.
#
#   sudo bash host/wod-host.sh setup                     # once, on your hosting box
#   sudo bash host/wod-host.sh add huikupaa "Huikupaa"   # new client
#   sudo bash host/wod-host.sh list | stop ID | start ID | archive ID | backup | update | logs ID
set -euo pipefail

ROOT=/opt/wod-host
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"   # this repo checkout
HOSTENV="$ROOT/host.env"

die() { echo "Error: $*" >&2; exit 1; }
need_root() { [ "$(id -u)" = 0 ] || die "run with sudo"; }
hv() { grep -E "^$1=" "$HOSTENV" 2>/dev/null | cut -d= -f2- || true; }
setv() {  # setv FILE KEY VALUE  (adds the key if missing; value is taken literally)
  local f=$1 k=$2
  if grep -qE "^$k=" "$f"; then
    K="$k" V="$3" awk 'BEGIN{FS=OFS="="} $1==ENVIRON["K"]{print ENVIRON["K"] "=" ENVIRON["V"]; next} {print}' "$f" > "$f.tmp" && cat "$f.tmp" > "$f" && rm -f "$f.tmp"
  else echo "$k=$3" >> "$f"; fi
}
ask() {  # ask VAR "Question" [default]
  local ans; read -r -p "$2${3:+ [$3]}: " ans < /dev/tty || true
  printf -v "$1" '%s' "${ans:-${3:-}}"
}
valid_id() { [[ "$1" =~ ^[a-z0-9]([a-z0-9-]{0,30}[a-z0-9])?$ ]] || die "client ID must be lowercase letters, numbers and dashes (e.g. jm-portable)"; }
cdir() { echo "$ROOT/clients/$1"; }
dc() { (cd "$(cdir "$1")" && shift && docker compose "$@"); }

setup() {
  need_root
  command -v docker >/dev/null || { echo "Installing Docker..."; curl -fsSL https://get.docker.com | sh; }
  systemctl enable --now docker
  mkdir -p "$ROOT/clients" "$ROOT/archive"
  cp "$SRC/host/docker-compose.host.yml" "$ROOT/docker-compose.yml"
  touch "$HOSTENV"; chmod 600 "$HOSTENV"
  docker network inspect wodnet >/dev/null 2>&1 || docker network create wodnet >/dev/null

  local v
  ask v "Your domain for client links (e.g. westoahudigital.com)" "$(hv HOST_DOMAIN)";      setv "$HOSTENV" HOST_DOMAIN "$v"
  ask v "Cloudflare Tunnel token" "$(hv TUNNEL_TOKEN)";                                       setv "$HOSTENV" TUNNEL_TOKEN "$v"
  ask v "WOD AWS access key (Bedrock-only IAM user, used by all hosted clients)" "$(hv AWS_ACCESS_KEY_ID)"; setv "$HOSTENV" AWS_ACCESS_KEY_ID "$v"
  ask v "WOD AWS secret key" "$(hv AWS_SECRET_ACCESS_KEY)";                                   setv "$HOSTENV" AWS_SECRET_ACCESS_KEY "$v"
  ask v "S3 backup bucket (blank to skip)" "$(hv BACKUP_BUCKET)";                             setv "$HOSTENV" BACKUP_BUCKET "$v"
  ask v "Memory limit per client" "$(hv MEM_LIMIT || true)"; setv "$HOSTENV" MEM_LIMIT "${v:-700m}"

  ln -sf "$HOSTENV" "$ROOT/.env"
  (cd "$ROOT" && docker compose pull -q && docker compose up -d)
  echo
  echo "== Hosting box ready =="
  echo "Next: sudo bash $0 add <client-id> \"Business Name\""
}

add() {
  need_root
  local id=${1:-} name=${2:-}
  [ -n "$id" ] && [ -n "$name" ] || die 'usage: add <client-id> "Business Name"'
  valid_id "$id"
  [ -f "$HOSTENV" ] || die "run setup first"
  local d; d=$(cdir "$id")
  [ -e "$d" ] && die "client $id already exists ($d)"
  [ -e "$ROOT/archive/$id" ] && die "an archived client already uses $id; pick another ID"

  mkdir -p "$d/data"
  cp "$SRC/host/docker-compose.client.yml" "$d/docker-compose.yml"
  cp "$SRC/.env.example" "$d/.env"; chmod 600 "$d/.env"
  echo "COMPOSE_PROJECT_NAME=wod-$id" >> "$d/.env"

  local industry city phone domain url
  ask industry "Industry (e.g. Plumbing)"
  ask city "Town" "Kapolei"
  ask phone "Business phone"
  domain=$(hv HOST_DOMAIN); url="https://$id.$domain"

  setv "$d/.env" BUSINESS_NAME "$name"
  setv "$d/.env" BUSINESS_INDUSTRY "$industry"
  setv "$d/.env" BUSINESS_CITY "$city"
  setv "$d/.env" BUSINESS_PHONE "$phone"
  setv "$d/.env" SITE_ID "$id"
  setv "$d/.env" PUBLIC_BASE_URL "$url"
  setv "$d/.env" MEM_LIMIT "$(hv MEM_LIMIT)"
  setv "$d/.env" TUNNEL_TOKEN ""          # the shared tunnel handles this client
  for k in AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY BACKUP_BUCKET; do setv "$d/.env" "$k" "$(hv $k)"; done
  for k in ADMIN_TOKEN CREW_SECRET; do setv "$d/.env" "$k" "$(openssl rand -hex 24)"; done
  chown -R 1000:1000 "$d/data"

  dc "$id" pull -q
  dc "$id" up -d
  echo -n "Starting"
  for _ in $(seq 1 30); do
    docker exec "wod-$id-app" curl -fs http://localhost:8000/healthz >/dev/null 2>&1 && { echo " ok"; break; }
    echo -n "."; sleep 2
  done

  echo
  echo "== $name is hosted =="
  echo "1. Cloudflare → Zero Trust → Networks → Tunnels → your tunnel → Public hostnames → Add:"
  echo "     Subdomain: $id    Domain: $domain    Service: http://wod-$id-app:8000"
  echo "2. Dashboard:  $url"
  echo "   Crew app:   $url/crew"
  echo "   Admin token: $(grep ^ADMIN_TOKEN= "$d/.env" | cut -d= -f2)   (save it in your password manager)"
  echo "3. Twilio / Stripe / social keys for this client go in $d/.env, then: sudo bash $0 restart $id"
}

list() {
  printf "%-22s %-30s %-10s %s\n" CLIENT BUSINESS STATUS MEMORY
  for d in "$ROOT"/clients/*/; do
    [ -f "$d/.env" ] || continue
    local id; id=$(basename "$d")
    local name; name=$(grep ^BUSINESS_NAME= "$d/.env" | cut -d= -f2-)
    local st; st=$(docker inspect -f '{{.State.Health.Status}}' "wod-$id-app" 2>/dev/null || echo stopped)
    local mem; mem=$(docker stats --no-stream --format '{{.MemUsage}}' "wod-$id-app" 2>/dev/null || echo -)
    printf "%-22s %-30s %-10s %s\n" "$id" "${name:0:30}" "$st" "$mem"
  done
}

archive() {  # stops a client and keeps its data; nothing is deleted
  need_root
  local id=${1:-}; valid_id "$id"; local d; d=$(cdir "$id"); [ -d "$d" ] || die "no client $id"
  dc "$id" down
  tar -czf "$ROOT/archive/$id-$(date +%Y%m%d).tar.gz" -C "$ROOT/clients" "$id"
  mv "$d" "$ROOT/archive/$id"
  echo "Archived $id → $ROOT/archive/ (remove its public hostname in Cloudflare)"
}

backup() {
  for d in "$ROOT"/clients/*/; do
    [ -f "$d/.env" ] || continue
    local id; id=$(basename "$d"); echo "== $id"
    docker exec "wod-$id-app" python jobs.py backup || echo "backup failed for $id"
  done
}

update() {
  need_root
  for d in "$ROOT"/clients/*/; do
    [ -f "$d/.env" ] || continue
    (cd "$d" && docker compose pull -q && docker compose up -d)
  done
  docker image prune -f >/dev/null
  list
}

cmd=${1:-help}; shift || true
case "$cmd" in
  setup) setup ;;
  add) add "$@" ;;
  list) list ;;
  stop) valid_id "${1:-}"; dc "$1" stop ;;
  start) valid_id "${1:-}"; dc "$1" up -d ;;
  restart) valid_id "${1:-}"; dc "$1" up -d --force-recreate ;;
  logs) valid_id "${1:-}"; dc "$1" logs --tail 100 -f ;;
  archive) archive "$@" ;;
  backup) backup ;;
  update) update ;;
  *) sed -n 2,8p "$0" ;;
esac
