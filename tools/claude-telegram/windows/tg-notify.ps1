# tg-notify для Windows (игровой ПК): сообщение пользователю в Telegram через сервер HomeLab.
#   powershell -NoProfile -File "$HOME\.claude\tg-notify.ps1" "текст"
# Текст уходит по SSH на сервер, там его отправляет ~/.local/bin/tg-notify.
# Ключ homelab_notify на сервере ограничен (command=...): он умеет только это — ни входа, ни других команд.
# Токена бота на ПК нет.
param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Text)

$msg = ($Text -join ' ').Trim()
if (-not $msg) { $msg = [Console]::In.ReadToEnd().Trim() }
if (-not $msg) { Write-Error 'tg-notify: пустой текст'; exit 1 }

# Windows PowerShell 5.1 по умолчанию шлёт в ssh не UTF-8 — кириллица сломается.
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)

$msg | ssh -i "$HOME\.ssh\homelab_notify" -o BatchMode=yes -o ConnectTimeout=10 sparrow@spalab.duckdns.org
if ($LASTEXITCODE -ne 0) { Write-Error "tg-notify: не удалось отправить (ssh код $LASTEXITCODE)"; exit 1 }
