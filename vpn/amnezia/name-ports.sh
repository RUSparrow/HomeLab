#!/bin/bash
# Имена клиентов VPN на панели. Для сайтов сервера все клиенты выглядят одним адресом, поэтому каждому
# выделен свой диапазон исходящих портов: 10.8.1.N → N*1000+10000…+999. Шлюз пишет порт в журнал,
# панель (visits.py) узнаёт по нему клиента. Касается только сайтов сервера; прочий трафик не меняется.
#
# Запускать на сервере: ставит правила сразу, без перезапуска VPN, и прописывает их в запуск контейнера.
# Повторить, если приложение Amnezia пересоздало контейнер. Убрать: name-ports.sh off
set -e
C=amnezia-awg2

docker exec -i "$C" sh -c 'cat > /opt/amnezia/name-ports.sh' <<'EOF'
for n in $(seq 1 20); do
  p=$((n * 1000 + 10000))
  r="POSTROUTING -s 10.8.1.$n -d 192.168.0.176 -p tcp -m multiport --dports 80,443,8080:8098 -j MASQUERADE --to-ports $p-$((p + 999))"
  while iptables -t nat -D $r 2>/dev/null; do :; done
  [ "$1" = off ] || iptables -t nat -I $r
done
EOF
docker exec "$C" sh /opt/amnezia/name-ports.sh "$1"

# Строка в start.sh перед последней командой (tail); ошибка в ней запуску VPN не мешает
docker exec "$C" sed -i '/name-ports.sh/d' /opt/amnezia/start.sh
[ "$1" = off ] || docker exec "$C" sed -i 's|^tail -f /dev/null|sh /opt/amnezia/name-ports.sh\n&|' /opt/amnezia/start.sh
docker exec "$C" bash -n /opt/amnezia/start.sh
