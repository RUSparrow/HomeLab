# «YouTube без рекламы» для Samsung Tizen

Приложение для телевизора Samsung UE43RU7472 (Tizen 5.0, 192.168.0.168): обычный интерфейс YouTube для ТВ
(youtube.com/tv) без рекламы и со SponsorBlock. Вход в аккаунт — кодом на yt.be/activate.

Основа — TizenTube Standalone 2.1.1 и скрипт `@foxreis/tizentube` (https://github.com/reisxd/TizenTube, GPL-3.0,
лицензия в `src/LICENSE`). Отличия: скрипт лежит в приложении и обновляется с нашего сервера, без jsDelivr и TizenBrew;
этапы запуска на экране; скрипт вставляется до загрузки страницы; свои название и иконки.

Правки вносятся прямо в собранный `src/service/dist/index.js` (Node 4 на ТВ); `src/service/index.js` и `utils/` — исходники TizenTube для справки, они не собираются.

## Как работает
1. Приложение (`src/index.html`) запускает свою службу (`src/service/dist/index.js`, Node 4.4.3 на ТВ) и закрывается.
2. Служба через sdbd самого ТВ (127.0.0.1:26101) открывает приложение заново в режиме отладки, подключается к нему
   по CDP, ставит скрипт (`Page.addScriptToEvaluateOnNewDocument`) и открывает https://www.youtube.com/tv.
3. При старте служба забирает свежий скрипт: `http://192.168.0.176:8098/inject.js` + `inject.js.sig`, проверяет подпись RSA
   (публичный ключ вшит, `sign.pub`), сохраняет в `/home/owner/share/hometube-inject.js`.
   Порядок: свежий с сервера → сохранённый → встроенный. Порт 8098 — шлюз `web/gateway`, только домашняя сеть.

Режим разработчика на ТВ: **Host PC IP = 127.0.0.1** (без этого шаг 2 невозможен; экран загрузки подскажет).
Режим прокси TizenTube на Tizen 5 не работает (браузер шлёт запрос /player с пустым телом → 400).

## Обновить скрипт (без ТВ и режима разработчика)
```bash
./publish.sh --npm   # свежий скрипт TizenTube с npm; без --npm — текущий src/service/dist/userScript.js
```
Свои правки — в `extra.js` (добавляется в конец inject.js). ТВ получит их при следующем запуске приложения.

## Переустановить приложение (меняется src/index.html или служба)
1. Пользователь: Приложения → 12345 → Host PC IP = 192.168.0.176 → перезагрузить ТВ.
2. `python3 package.py` → `out/*.wgt`, затем
   `~/tizen-studio/tools/ide/bin/tizen install -s 192.168.0.168:26101 -n <файл>.wgt -- out`.
3. Пользователь возвращает Host PC IP = 127.0.0.1 и перезагружает ТВ.

## Что нужно на сервере (не ставится манифестом)
- Tizen Studio CLI в `~/tizen-studio` (установщик `web-cli_Tizen_Studio_5.1_ubuntu-64.bin`, лежит в `tools/tv/`).
- Сертификат автора `~/tizen-studio-data/keystore/author/hometube.p12`, профиль подписи `hometube`,
  пароль — `~/.config/homelab/tizen-cert-password`. Связки ключей нет, поэтому `package.py` вводит пароль сам.
- Ключ подписи обновлений `~/.config/homelab/hometube-sign.key` (публичная часть — `sign.pub`).
  Потеря сертификата автора → ТВ не примет обновление поверх, придётся удалить приложение и поставить заново.
