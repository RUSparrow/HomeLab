#!/bin/bash
# Проверка манифеста на «чистом ПК»: Ubuntu 24.04 с systemd в Docker-контейнере.
# Настоящая ВМ на ProDesk не поднимается — VT-x выключен в BIOS.
# Ставит всё по шагам README (секреты — пустые примеры), запускает плейбук дважды
# (второй прогон должен быть changed=0) и проверяет сервисы. Сеть хоста не трогает.
#
#   ansible/test/run-test.sh          — проверить закоммиченный HEAD
#   ansible/test/run-test.sh --keep   — не удалять машину после теста (docker exec -it homelab-ansible-test bash)
#   ansible/test/run-test.sh --clean  — только удалить машину и её тома
set -euo pipefail
NAME=homelab-ansible-test
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(git -C "$HERE" rev-parse --show-toplevel)
LOGS=/tmp/$NAME; mkdir -p "$LOGS"

clean() { docker rm -f $NAME >/dev/null 2>&1 || true; docker volume rm $NAME-docker $NAME-containerd >/dev/null 2>&1 || true; }
[ "${1:-}" = "--clean" ] && { clean; echo "Удалено."; exit 0; }

clean
docker build -q -t $NAME "$HERE" >/dev/null
# Свои тома под /var/lib/docker и containerd: overlay поверх overlay не работает
docker run -d --name $NAME --hostname ProDesk-test --privileged --cgroupns=private \
  --tmpfs /run --tmpfs /run/lock \
  -v $NAME-docker:/var/lib/docker -v $NAME-containerd:/var/lib/containerd $NAME >/dev/null
sleep 5
docker exec $NAME mount --make-rshared /     # node-exporter монтирует / с rslave, как на железе

# Шаги 1–3 из README; репозиторий — закоммиченный HEAD (то, что уйдёт в git)
git -C "$REPO" archive --prefix=HomeLab/ HEAD | docker exec -i $NAME tar -x -C /home/sparrow
docker exec $NAME chown -R sparrow:sparrow /home/sparrow/HomeLab
docker exec -u sparrow -w /home/sparrow/HomeLab $NAME bash -c '
set -e; echo test > /tmp/bp
sudo -S apt-get update -qq < /tmp/bp >/dev/null 2>&1
sudo -S apt-get install -y -qq git ansible < /tmp/bp >/dev/null 2>&1
for f in vpn/duckdns tools/autodealfinder web/pricefinder; do cp $f/.env.example $f/.env; done
sed -i "s/^PRICEFINDER_DB_PASSWORD=.*/PRICEFINDER_DB_PASSWORD=testpass123/" web/pricefinder/.env'

play() {
  docker exec -u sparrow -w /home/sparrow/HomeLab/ansible $NAME bash -c \
    'ANSIBLE_FORCE_COLOR=0 ansible-playbook install-homelab.yml --diff --become-password-file /tmp/bp' > "$LOGS/run$1.log" 2>&1 \
    || { echo "Прогон $1 упал, лог: $LOGS/run$1.log"; grep -E 'fatal:|failed:' "$LOGS/run$1.log" | cut -c1-300; exit 1; }
  grep -A1 'PLAY RECAP' "$LOGS/run$1.log" | tail -1
}
echo "Прогон 1 (установка, ~20 мин)…"; play 1
echo "Прогон 2 (повтор, ждём changed=0)…"; play 2
grep -q 'changed=0 ' "$LOGS/run2.log" || { echo "Повтор что-то меняет:"; grep -B3 '^changed' "$LOGS/run2.log" | grep TASK; }

sleep 30
docker exec $NAME bash -c '
for s in docker plexmediaserver postgresql fail2ban fail2ban-detail-exporter smbd clamav-nightly.timer; do
  printf "  %-26s %s\n" $s $(systemctl is-active $s); done
echo "  не работают: $(docker ps -a --format "{{.Names}}:{{.Status}}" | grep -vE ":Up|:Created" | grep -v autodealfinder || echo нет)"
printf "  сайты (https):"; for p in 443 8080 8081 8082 8083 8084 8085 8086 8087 8088; do
  printf " %s=%s" $p $(curl -sk -o /dev/null -w "%{http_code}" --max-time 5 https://localhost:$p/); done; echo
printf "  прочее:"; for p in 3000 9090 8384 32400; do
  printf " %s=%s" $p $(curl -s -o /dev/null -w "%{http_code}" --max-time 5 http://localhost:$p/); done; echo'
echo "  (autodealfinder перезапускается — у него пустой токен, это нормально)"
[ "${1:-}" = "--keep" ] && echo "Машина оставлена: docker exec -it $NAME bash" || { clean; echo "Машина удалена."; }
