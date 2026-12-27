# Ссылки `homelab:` на ПК с Windows

Кнопки сайта «Файлы» (:8088) открывают программы на компьютере:

| Кнопка | Ссылка | Что делает |
|---|---|---|
| FTP → FileZilla | `homelab:filezilla/логин:пароль@сервер:порт` | FileZilla с готовым входом |
| FTP → WinSCP | `winscp-ftp://…` | регистрирует сам WinSCP, здесь ничего не нужно |
| Syncthing → Включить / Пауза | `homelab:syncthing/on`, `homelab:syncthing/off` | папка HomeLab в Syncthing **этого ПК** (на сервере не меняется) |

Установка — один раз на каждом ПК, без прав администратора:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

Убрать: то же с `-Remove`. Обработчик принимает только эти формы ссылок и только наш сервер.
Ключ Syncthing читается из его настроек на этом ПК и никуда не передаётся.
