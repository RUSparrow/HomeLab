# Установка Baitguard на игровой ПК. Запуск: PowerShell «от имени администратора» из папки с файлами,
# под тем пользователем, которого защищаем (его папки и SID запоминаются для службы):
#   powershell -ExecutionPolicy Bypass -File .\install.ps1
#Requires -RunAsAdministrator
$ErrorActionPreference = 'Stop'
$Src = $PSScriptRoot
$Prog = Join-Path $env:ProgramFiles 'Baitguard'
$Data = Join-Path $env:ProgramData 'Baitguard'
$Server = 'spalab.duckdns.org'

function Set-LockedAcl([string]$path, [bool]$usersRead) {
    # Писать могут только SYSTEM и администраторы — иначе вор от имени пользователя
    # переписал бы белый список или сам скрипт службы.
    $acl = Get-Acl -LiteralPath $path
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($r in @($acl.Access)) { [void]$acl.RemoveAccessRule($r) }
    $sids = @('S-1-5-18', 'S-1-5-32-544')
    foreach ($sid in $sids) {
        $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule(
                    (New-Object Security.Principal.SecurityIdentifier($sid)), 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')))
    }
    if ($usersRead) {
        $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule(
                    (New-Object Security.Principal.SecurityIdentifier('S-1-5-32-545')), 'ReadAndExecute', 'ContainerInherit,ObjectInherit', 'None', 'Allow')))
    }
    Set-Acl -LiteralPath $path -AclObject $acl
}

$user = [Security.Principal.WindowsIdentity]::GetCurrent()
Write-Host "Защищаемый пользователь: $($user.Name)"

# 1. Остановить старую версию (переустановка).
foreach ($t in 'Baitguard', 'Baitguard-Agent') {
    Stop-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue
}
Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object { $_.CommandLine -like '*Baitguard\baitguard.ps1*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

# 2. Папки и файлы.
foreach ($d in $Prog, $Data, (Join-Path $Data 'incidents'), (Join-Path $Data 'quarantine'), (Join-Path $Data 'outbox'), (Join-Path $Data 'ssh')) {
    New-Item -ItemType Directory -Path $d -Force | Out-Null
}
Set-LockedAcl $Prog $true
Set-LockedAcl $Data $true
Set-LockedAcl (Join-Path $Data 'ssh') $false
Set-LockedAcl (Join-Path $Data 'quarantine') $false
Copy-Item (Join-Path $Src 'baitguard.ps1'), (Join-Path $Src 'bg-core.ps1') $Prog -Force
Copy-Item (Join-Path $Src 'baits.json') $Data -Force

# Белый список: из репозитория + то, что уже добавлено на этом ПК (release -Trust).
$allow = Get-Content (Join-Path $Src 'allow.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$allowFile = Join-Path $Data 'allow.json'
if (Test-Path $allowFile) {
    $old = Get-Content $allowFile -Raw -Encoding UTF8 | ConvertFrom-Json
    $allow.signers = @(@($allow.signers) + @($old.signers) | Select-Object -Unique)
    $allow.paths = @(@($allow.paths) + @($old.paths) | Select-Object -Unique)
}
[IO.File]::WriteAllText($allowFile, ($allow | ConvertTo-Json -Depth 4), (New-Object Text.UTF8Encoding $false))

# Папки пользователя для службы (у SYSTEM свои %APPDATA%).
$onedrive = $env:OneDrive
if (-not $onedrive) { $onedrive = $env:OneDriveConsumer }
$cfg = @{
    user = $user.Name
    sid  = $user.User.Value
    env  = @{
        APPDATA      = [Environment]::GetFolderPath('ApplicationData')
        LOCALAPPDATA = [Environment]::GetFolderPath('LocalApplicationData')
        USERPROFILE  = [Environment]::GetFolderPath('UserProfile')
        DESKTOP      = [Environment]::GetFolderPath('Desktop')
        DOCUMENTS    = [Environment]::GetFolderPath('MyDocuments')
        OneDrive     = $onedrive
    }
}
[IO.File]::WriteAllText((Join-Path $Data 'config.json'), ($cfg | ConvertTo-Json -Depth 4), (New-Object Text.UTF8Encoding $false))

# 3. Ключ SSH службы (читает только SYSTEM и администраторы).
$key = Join-Path $Data 'ssh\id_ed25519'
if (-not (Test-Path $key)) {
    & ssh-keygen.exe -q -t ed25519 -N '""' -C 'gaming-pc baitguard' -f $key
    if ($LASTEXITCODE) { throw 'ssh-keygen не сработал (нужен «Клиент OpenSSH» в компонентах Windows)' }
}
$kh = Join-Path $Data 'ssh\known_hosts'
$scan = & ssh-keyscan.exe -t ed25519 $Server 2>$null
if ($scan) { $scan | Set-Content -Path $kh -Encoding Ascii } else { Write-Warning "Сервер $Server недоступен — known_hosts не записан; запустите install.ps1 ещё раз из дома или с VPN." }

# 4. Задания планировщика.
$ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$script = Join-Path $Prog 'baitguard.ps1'
$settings = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew
$svc = New-ScheduledTaskAction -Execute $ps -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`" run"
$sys = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
Register-ScheduledTask -TaskName 'Baitguard' -Action $svc -Trigger (New-ScheduledTaskTrigger -AtStartup) -Principal $sys `
    -Settings $settings -Description 'Baitguard: приманки для программ-воров (служба)' -Force | Out-Null
$agent = New-ScheduledTaskAction -Execute $ps -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`" agent"
$me = New-ScheduledTaskPrincipal -UserId $user.Name -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName 'Baitguard-Agent' -Action $agent -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $user.Name) -Principal $me `
    -Settings $settings -Description 'Baitguard: окно с кнопками для пользователя' -Force | Out-Null

# 5. Обучение на 14 дней (только при первой установке) и запуск.
if (-not (Test-Path (Join-Path $Data 'mode.json'))) { & $ps -NoProfile -ExecutionPolicy Bypass -File $script mode learn -Days 14 }
Start-ScheduledTask -TaskName 'Baitguard'
Start-ScheduledTask -TaskName 'Baitguard-Agent'

Write-Host ''
Write-Host 'Готово. Добавьте на сервере в ~/.ssh/authorized_keys строку (Claude сделает это сам, если прислать её в чат):'
$pub = (Get-Content "$key.pub" -Raw).Trim()
Write-Host ('command="/home/sparrow/HomeLab/tools/osta-bot/osta-ssh baitguard",restrict ' + $pub)
Write-Host ''
Write-Host "Журнал: $Data\baitguard.log   Состояние: $Data\status.json"
