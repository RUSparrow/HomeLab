# HomeLab Print — приложение для Windows, macOS, Linux

Тот же интерфейс, что у сайта :8091 (`../web` кладётся в пакет), в оболочке Electron. Интернет и сервер не нужны.

- **PDF** открывается сразу; **Word** (docx/doc/odt/rtf) превращается в PDF по очереди:
  MS Word на Windows (COM) → LibreOffice, если установлен → сервер HomeLab (`https://spalab.duckdns.org:8091/api/convert`, только из дома/VPN).
- **Печать**: листы рисуются в 300 dpi с точным размером бумаги (`@page`), «На принтер» печатает сразу на выбранный
  принтер системы, «Печать…» открывает системный диалог.
- Файлы открываются двойным щелчком (ассоциации pdf/docx/doc/odt/rtf) или перетаскиванием.

## Сборка

```sh
cd web/print/desktop
npm install && node node_modules/electron/install.js   # Node 22 (nvm), umask 022
npx electron-builder --linux                           # AppImage + deb
npx electron-builder --mac --x64 --arm64               # zip, без подписи
# Windows (установщику NSIS нужен wine — собираем в контейнере):
docker run --rm -v "$PWD/..":/project -w /project/desktop electronuserland/builder:wine \
  bash -c "npx electron-builder --win; chown -R $(id -u):$(id -g) dist"
cp dist/HomeLab-Print-Setup-*.exe dist/*win-x64.zip dist/*.AppImage dist/*.deb dist/*mac-*.zip ../web/download/
```

`../web/download/` в git не хранится; ссылки «Скачать приложение» — в `../web/index.html` (при новой версии поправить имена).

Без подписи: Windows SmartScreen — «Подробнее → Выполнить в любом случае»; macOS — правый щелчок по приложению → «Открыть».

Проверка на сервере без экрана Wayland: `DISPLAY=:0 XAUTHORITY=/run/user/1000/.mutter-Xwaylandauth.* npx electron --no-sandbox .`
