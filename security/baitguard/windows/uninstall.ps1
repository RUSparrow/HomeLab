# Удаление Baitguard с ПК: задания, правила брандмауэра, приманки (только свои, неизменённые) и программа.
# Инциденты, карантин и ключ остаются в C:\ProgramData\Baitguard — удалите папку сами, если не нужны.
#Requires -RunAsAdministrator
$ErrorActionPreference = 'Stop'
$Prog = Join-Path $env:ProgramFiles 'Baitguard'
$Data = Join-Path $env:ProgramData 'Baitguard'

foreach ($t in 'Baitguard', 'Baitguard-Agent') {
    Stop-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $t -Confirm:$false -ErrorAction SilentlyContinue
}
Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object { $_.CommandLine -like '*Baitguard\baitguard.ps1*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Get-NetFirewallRule -DisplayName 'Baitguard *' -ErrorAction SilentlyContinue | Remove-NetFirewallRule

$planted = Join-Path $Data 'planted.json'
if (Test-Path $planted) {
    $p = Get-Content $planted -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($b in $p.PSObject.Properties) {
        if (-not (Test-Path -LiteralPath $b.Name)) { continue }
        if ((Get-FileHash -LiteralPath $b.Name -Algorithm SHA256).Hash -eq $b.Value.sha256) {
            Remove-Item -LiteralPath $b.Name -Force
            Write-Host "убрана приманка $($b.Name)"
        } else { Write-Warning "не трогаю (файл изменён): $($b.Name)" }
    }
    Remove-Item $planted -Force
}
if (Test-Path $Prog) { Remove-Item $Prog -Recurse -Force }
Write-Host 'Baitguard удалён. Замороженные процессы (если были) завершите в диспетчере задач или перезагрузкой.'
Write-Host "Данные остались в $Data."
