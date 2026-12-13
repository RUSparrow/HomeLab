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
LAST="$(ls "$BASE"/reports/scan-*.log 2>/dev/null | tail -1)"
{
  # Найденное в прошлый раз проверяем снова, пока оно лежит на диске.
  [ -n "$LAST" ] && sed -n 's|^/scan/\(.*\): .* FOUND$|\1|p' "$LAST" | while read -r f; do
    f="$(echo "$f" | sed -e 's|^homelab|/home/sparrow/HomeLab|' -e 's|^downloads|/home/sparrow/Downloads|' -e 's|^media|/mnt/media|')"
    [ -f "$f" ] && echo "$f"
  done
  find /home/sparrow/HomeLab -xdev \( -name .git -o -path "$BASE" \
      -o -path '/home/sparrow/HomeLab/monitoring/*/data' \
      -o -path /home/sparrow/HomeLab/tools/homeassistant/data \
      -o -path /home/sparrow/HomeLab/tools/syncthing/data/config \
      -o -path /home/sparrow/HomeLab/security/filecheck/data \
      -o -path /home/sparrow/HomeLab/graphify-out \) -prune \
    -o -type f "${NEWER[@]}" -print
  find /home/sparrow/Downloads /mnt/media -type f "${NEWER[@]}" -print
} 2>/dev/null | sort -u | sed -e 's|^/home/sparrow/HomeLab|/scan/homelab|' \
                    -e 's|^/home/sparrow/Downloads|/scan/downloads|' \
                    -e 's|^/mnt/media|/scan/media|' > "$LIST"

if [ ! -s "$LIST" ]; then
  # Короткий отчёт, чтобы панель видела: проверка была не нужна.
  printf 'ClamAV scheduled scan\nStarted: %s\nSkipped: no new or changed files\n\nInfected files: 0\nClamAV exit code: 0\n' \
    "$(date -Is)" > "$REPORT"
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

  # Нашёл вирус или сломался — сразу сообщение в Telegram.
  if [ "$RESULT" -eq 1 ]; then
    { echo "ClamAV нашёл заражённые файлы:"; grep ' FOUND$' "$REPORT" | sed 's|^/scan/||' | head -20
      echo "Отчёт: $REPORT"; } | /home/sparrow/.local/bin/tg-notify
  elif [ "$RESULT" -ne 0 ]; then
    /home/sparrow/.local/bin/tg-notify "ClamAV: ночная проверка завершилась с ошибкой ($RESULT). Отчёт: $REPORT"
  fi
  exit "$RESULT"
} > "$REPORT" 2>&1
