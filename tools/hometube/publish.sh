#!/bin/bash
# Обновление «YouTube без рекламы» по Wi-Fi: собрать inject.js (скрипт TizenTube + extra.js), подписать, выложить в updates/.
# ТВ забирает его с http://192.168.0.176:8098/ при запуске службы и проверяет подпись (ключ: ~/.config/homelab/hometube-sign.key).
#   ./publish.sh          — выложить текущий src/service/dist/userScript.js
#   ./publish.sh --npm    — сначала скачать свежий @foxreis/tizentube с npm
set -euo pipefail
cd "$(dirname "$0")"
if [ "${1:-}" = "--npm" ]; then
  url=$(curl -s https://registry.npmjs.org/@foxreis/tizentube/latest | python3 -c "import sys,json;d=json.load(sys.stdin);print(d['dist']['tarball'])")
  tmp=$(mktemp -d); curl -sL "$url" | tar xz -C "$tmp"; cp "$tmp/package/dist/userScript.js" src/service/dist/userScript.js; rm -rf "$tmp"
  echo "userScript: $url"
fi
# diag.js — до скрипта (ловит ошибки и сырые ответы); сам скрипт — в try, чтобы его падение было видно в журнале
{ [ -f diag.js ] && cat diag.js; echo; echo 'try {'; cat src/service/dist/userScript.js; echo; echo '; window.__hlBeacon && window.__hlBeacon("tizentube", "загружен"); } catch (e) { window.__hlBeacon && window.__hlBeacon("tizentube-crash", e && (e.stack || e.message)); }'; [ -f extra.js ] && { echo; cat extra.js; }; } > updates/inject.js
openssl dgst -sha256 -sign ~/.config/homelab/hometube-sign.key updates/inject.js | base64 -w0 > updates/inject.js.sig
openssl dgst -sha256 -verify sign.pub -signature <(base64 -d updates/inject.js.sig) updates/inject.js
ls -la updates
