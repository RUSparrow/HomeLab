#!/bin/bash
# Сертификат для сайтов шлюза: Let's Encrypt с DNS-проверкой через DuckDNS (порты наружу не нужны).
# Запускает homelab-cert.timer раз в день; продлевает, когда до конца меньше 30 дней.
# Нет токена или Let's Encrypt недоступен, а сертификата ещё нет — кладёт временный самоподписанный,
# чтобы шлюз всё равно стартовал (браузер тогда предупредит).
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
DOMAIN=$(grep -oP 'default\s+"\K[^"]+' "$HERE/tls.conf")
TOKEN=$(grep -oP '^DUCKDNS_TOKEN=\K.*' "$REPO/vpn/duckdns/.env" 2>/dev/null || true)
CERTS=$HERE/certs
LEGO_IMAGE=goacme/lego:v5.8.1
mkdir -p "$CERTS/lego"

if [ -n "$TOKEN" ]; then
  docker run --rm --user "$(id -u):$(id -g)" -e DUCKDNS_TOKEN="$TOKEN" -e DUCKDNS_PROPAGATION_TIMEOUT=300 \
    -v "$CERTS/lego:/data" "$LEGO_IMAGE" run --path /data --accept-tos --domains "$DOMAIN" \
    --dns duckdns --dns.resolvers 1.1.1.1:53 --renew-days 30 --no-random-sleep \
    || echo "Let's Encrypt: не получилось, оставляю текущий сертификат" >&2
else
  echo "Нет DUCKDNS_TOKEN в vpn/duckdns/.env — Let's Encrypt пропущен" >&2
fi

crt=$(find "$CERTS/lego" -name "$DOMAIN.crt" -path '*certificates*' 2>/dev/null | head -1)
key=${crt%.crt}.key
changed=0
if [ -n "$crt" ] && [ -f "$key" ]; then
  if ! cmp -s "$crt" "$CERTS/homelab.crt"; then
    install -m 0644 "$crt" "$CERTS/homelab.crt"
    install -m 0600 "$key" "$CERTS/homelab.key"
    changed=1
  fi
elif [ ! -f "$CERTS/homelab.crt" ]; then
  openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj "/CN=$DOMAIN" -addext "subjectAltName=DNS:$DOMAIN" \
    -keyout "$CERTS/homelab.key" -out "$CERTS/homelab.crt" 2>/dev/null
  chmod 0644 "$CERTS/homelab.crt"; chmod 0600 "$CERTS/homelab.key"
  echo "Временный самоподписанный сертификат" >&2
  changed=1
fi
# Ключ читает nginx в контейнере (root) — владелец sparrow, права 0600 ему не мешают
if [ "$changed" = 1 ] && docker ps --format '{{.Names}}' | grep -qx websites; then
  docker exec websites nginx -s reload && echo "Шлюз перечитал сертификат"
fi
openssl x509 -in "$CERTS/homelab.crt" -noout -issuer -enddate
