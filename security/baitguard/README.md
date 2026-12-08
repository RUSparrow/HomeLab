# Baitguard — приманки для программ-воров

Раскладывает поддельные секреты (SSH-ключ, облачные ключи, кошелёк, `.env`, пароли Firefox и Bitwarden)
там, где их ищут программы-воры. Честным программам их читать незачем. Чужая программа, открывшая приманку:

1. не получает ни байта (ядро останавливает `open()`, fanotify);
2. замораживается вместе с потомками и корнем атаки — скриптом, который её запустил (cgroup v2);
3. теряет сеть (nftables, своя таблица `inet baitguard`; VPN, SSH и остальной сервер не затронуты);
4. попадает в инцидент с уликами (`/var/lib/baitguard/incidents/<id>/`), в Telegram приходит сообщение.

Дальше решает хозяин — ответ Claude в Telegram, тот выполняет:

| Ответ | Команда | Что происходит |
|---|---|---|
| «в карантин <id>» | `sudo baitguard quarantine <id>` | процесс убит; его файлы (не системные) — в `/var/lib/baitguard/quarantine/<id>/`, права 000, хранятся 30 дней |
| «удали <id>» | `sudo baitguard delete <id>` | то же, файлы удаляются сразу |
| «отпусти <id>» | `sudo baitguard release <id> [--trust]` | разморозить, вернуть сеть; `--trust` — в белый список |
| «верни <id>» | `sudo baitguard restore <id>` | вернуть файлы из карантина |

`sudo baitguard list` — инциденты, `sudo baitguard mode learn|enforce [--days N]` — режим.
Удалённую приманку служба возвращает за секунду и сообщает, кто удалил.

**Режимы.** Первые 7 дней — обучение: никого не трогает, только сообщает «кто бы попался» (раз в час на
программу). Своё — добавить правило в `allow.toml`. Потом — защита.

**Где что.** Код и настройки ставит Ansible (`--tags baitguard`) в папки root: `/usr/local/lib/baitguard/`,
`/etc/baitguard/{allow,baits}.toml`, команда `/usr/local/sbin/baitguard`. Служба от root не читает
`~/HomeLab`, иначе вор от имени sparrow мог бы переписать белый список или код. Правило, добавленное через
`--trust`, пишется в `/etc/baitguard/allow.toml` — перенести его в `allow.toml` репозитория и закоммитить.

**Тесты.** `sudo python3 -m unittest discover -s security/baitguard/tests` (без root — только часть).

Проект: `docs/superpowers/specs/2026-12-08-baitguard-design.md`.
