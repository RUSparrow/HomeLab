# Регистрирует ссылки homelab: для текущего пользователя Windows (без прав администратора). Один раз на ПК:
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
# Убрать: тот же файл с -Remove
param([switch]$Remove)
$ErrorActionPreference = 'Stop'
$Dir = Join-Path $env:LOCALAPPDATA 'HomeLabLinks'
$Key = 'HKCU:\Software\Classes\homelab'
if ($Remove) {
    if (Test-Path $Key) { Remove-Item $Key -Recurse }
    if (Test-Path "$Dir\homelab-link.ps1") { Remove-Item "$Dir\homelab-link.ps1" }
    'Ссылки homelab: удалены.'
    return
}
# Копия вне HomeLab: папка синхронизируется, и ссылка не должна зависеть от её содержимого
[void](New-Item -ItemType Directory -Force $Dir)
Copy-Item -LiteralPath "$PSScriptRoot\homelab-link.ps1" -Destination $Dir -Force
[void](New-Item -Path "$Key\shell\open\command" -Force)
Set-ItemProperty $Key '(default)' 'URL:HomeLab'
Set-ItemProperty $Key 'URL Protocol' ''
$ps = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
Set-ItemProperty "$Key\shell\open\command" '(default)' "`"$ps`" -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$Dir\homelab-link.ps1`" `"%1`""
"Готово: ссылки homelab: открывает $Dir\homelab-link.ps1"
