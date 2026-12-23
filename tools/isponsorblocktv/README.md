# iSponsorBlockTV

Пропускает рекламу YouTube на телевизоре Samsung (Series 7) в обычном приложении YouTube:
нажимает «Пропустить», как только кнопка доступна, на время рекламы выключает звук,
пропускает спонсорские вставки в роликах (база SponsorBlock). Телевизору ничего ставить не нужно.

Проект: https://github.com/dmunozv04/iSponsorBlockTV

## Первичная настройка (один раз, ТВ включён, YouTube на ТВ открыт)

1. На ТВ: YouTube → Настройки → «Подключить к ТВ по коду» (Link with TV code) — появится код.
2. На сервере:
   ```bash
   cd ~/HomeLab/tools/isponsorblocktv
   docker run --rm -it -v ./data:/app/data ghcr.io/dmunozv04/isponsorblocktv:latest setup-cli
   ```
   Ответы мастера: прокси — нет, добавить устройство — да, код с ТВ; категории `sponsor selfpromo interaction exclusive_access`;
   отправлять статистику — нет; mute ads — да; skip ads — да; autoplay — да; адрес API — Enter. Получится `data/config.json`.
3. Запуск: `docker compose up -d`, проверка: `docker logs -f isponsorblocktv`.

Привязка — по коду из YouTube, поэтому ТВ и сервер не обязаны быть в одной сети.
Если YouTube на ТВ «отвяжется» (сброс приложения) — повторить шаги 1–2.

Настроено 2026-12-24: привязан «YouTube on TV» (Samsung Series 7).
