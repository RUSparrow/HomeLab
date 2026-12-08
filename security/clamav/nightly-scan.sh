#!/usr/bin/env bash
set -uo pipefail

BASE="/home/sparrow/HomeLab/security/clamav"
REPORT="$BASE/reports/scan-$(date +%F-%H%M%S).log"
COMPOSE="$BASE/docker-compose.yml"
# Время прошлой проверки (ctime: его не подделать копированием с сохранением дат).
STAMP="$BASE/reports/.last-scan"
LIST="$BASE/reports/.changed-files"
NEW_STAMP="$(mktemp)"

# Проверяем только файлы, которые появились или изменились после прошлой проверки.
# Свои данные служб (метрики, логи, базы) меняются каждый день — их не считаем.
# Первая проверка — всё целиком.
NEWER=(); [ -f "$STAMP" ] && NEWER=(-cnewer "$STAMP")
{
  find /home/sparrow/HomeLab -xdev \( -name .git -o -path "$BASE" \
      -o -path '/home/sparrow/HomeLab/monitoring/*/data' \
      -o -path /home/sparrow/HomeLab/tools/homeassistant/data \
      -o -path /home/sparrow/HomeLab/tools/syncthing/data/config \
      -o -path /home/sparrow/HomeLab/graphify-out \) -prune \
    -o -type f "${NEWER[@]}" -print
  find /home/sparrow/Downloads /mnt/media -type f "${NEWER[@]}" -print
} 2>/dev/null | sed -e 's|^/home/sparrow/HomeLab|/scan/homelab|' \
                    -e 's|^/home/sparrow/Downloads|/scan/downloads|' \
                    -e 's|^/mnt/media|/scan/media|' > "$LIST"

if [ ! -s "$LIST" ]; then
  echo "$(date -Is) nothing changed since last scan, skipped" >> "$BASE/reports/skipped.log"
  touch -r "$NEW_STAMP" "$STAMP"; rm -f "$NEW_STAMP"
  exit 0
fi

mkdir -p "$BASE/reports"
# Храним отчёты за последние 60 дней.
find "$BASE/reports" -name 'scan-*.log' -mtime +60 -delete 2>/dev/null || true

# Контейнер остановится после проверки даже при ошибке.
cleanup() {
  docker compose -f "$COMPOSE" stop clamav >/dev/null 2>&1 || true
}
trap cleanup EXIT

{
  echo "ClamAV scheduled scan"
  echo "Started: $(date -Is)"
  echo "Changed files to scan: $(wc -l < "$LIST")"
  echo

  # Свежий образ; сигнатуры freshclam обновляет сам при старте.
  docker compose -f "$COMPOSE" pull -q clamav >/dev/null 2>&1 || true

  if ! docker compose -f "$COMPOSE" up -d clamav; then
    echo "ERROR: failed to start ClamAV container"
    exit 2
  fi

  echo "Waiting for ClamAV daemon..."

  READY=0
  for i in $(seq 1 120); do
    if docker exec clamav clamdscan --ping=1:1 >/dev/null 2>&1; then
      READY=1
      break
    fi
    sleep 5
  done

  if [ "$READY" -ne 1 ]; then
    echo "ERROR: ClamAV daemon did not become ready"
    docker logs --tail 80 clamav
    exit 2
  fi

  echo "Daemon ready: $(date -Is)"
  echo

  docker exec clamav clamdscan \
    --fdpass \
    --infected \
    --verbose \
    --file-list=/reports/.changed-files
  RESULT=$?
  # Отметка сдвигается только после удачной проверки (0 — чисто, 1 — найдено).
  [ "$RESULT" -le 1 ] && touch -r "$NEW_STAMP" "$STAMP"
  rm -f "$NEW_STAMP"

  echo
  echo "ClamAV exit code: $RESULT"
  echo "Finished: $(date -Is)"
  exit "$RESULT"
} > "$REPORT" 2>&1
