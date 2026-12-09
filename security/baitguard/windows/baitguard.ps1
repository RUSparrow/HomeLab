# Baitguard для Windows: приманки для программ-воров.
# Чужая программа открыла приманку → заморозить её (и запустивший её скрипт), отрезать от сети,
# сообщить окном на ПК и в Telegram с кнопками. Решения: quarantine | delete | release | restore.
#
#   baitguard.ps1 run                      служба (задание «Baitguard» от SYSTEM)
#   baitguard.ps1 plant                    разложить приманки, включить аудит
#   baitguard.ps1 mode learn|enforce [-Days 14]
#   baitguard.ps1 list                     инциденты
#   baitguard.ps1 quarantine|delete|release|restore <id> [-Trust]
#   baitguard.ps1 agent                    окно с кнопками (задание «Baitguard-Agent» при входе)
#   baitguard.ps1 test-thief               безопасный «вор»: читает приманку и ждёт 2 минуты
#
# Только PowerShell 5.1 и встроенное в Windows. Логика без WinAPI — в bg-core.ps1 (тесты Pester).
param(
    [Parameter(Position = 0)][string]$Command = 'help',
    [Parameter(Position = 1)][string]$Id,
    [int]$Days = 14,
    [switch]$Trust
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'bg-core.ps1')

$Data = Join-Path $env:ProgramData 'Baitguard'
$IncDir = Join-Path $Data 'incidents'
$QDir = Join-Path $Data 'quarantine'
$Outbox = Join-Path $Data 'outbox'
$ModeFile = Join-Path $Data 'mode.json'
$AllowFile = Join-Path $Data 'allow.json'
$BaitsFile = Join-Path $Data 'baits.json'
$PlantedFile = Join-Path $Data 'planted.json'
$ConfigFile = Join-Path $Data 'config.json'
$StatusFile = Join-Path $Data 'status.json'
$LogFile = Join-Path $Data 'baitguard.log'
$SshKey = Join-Path $Data 'ssh\id_ed25519'
$KnownHosts = Join-Path $Data 'ssh\known_hosts'
$SshExe = Join-Path $env:SystemRoot 'System32\OpenSSH\ssh.exe'
$Server = 'sparrow@spalab.duckdns.org'
$QuarantineDays = 30

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class BgNative {
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern IntPtr OpenProcess(uint access, bool inherit, int pid);
    [DllImport("kernel32.dll")]
    public static extern bool CloseHandle(IntPtr h);
    [DllImport("ntdll.dll")]
    public static extern int NtSuspendProcess(IntPtr h);
    [DllImport("ntdll.dll")]
    public static extern int NtResumeProcess(IntPtr h);
    const uint PROCESS_SUSPEND_RESUME = 0x0800;
    public static bool Suspend(int pid) { return Call(pid, true); }
    public static bool Resume(int pid) { return Call(pid, false); }
    static bool Call(int pid, bool suspend) {
        IntPtr h = OpenProcess(PROCESS_SUSPEND_RESUME, false, pid);
        if (h == IntPtr.Zero) return false;
        try { return (suspend ? NtSuspendProcess(h) : NtResumeProcess(h)) == 0; }
        finally { CloseHandle(h); }
    }
}
'@

# ---------- мелочи ----------

function Write-BgLog([string]$msg) {
    $line = (Get-Date).ToString('s') + ' ' + $msg
    try { [IO.File]::AppendAllText($LogFile, $line + "`r`n", (New-Object Text.UTF8Encoding $false)) } catch { }
    Write-Host $line
}

function Read-Json([string]$path) {
    if (-not (Test-Path -LiteralPath $path)) { return $null }
    return [IO.File]::ReadAllText($path) | ConvertFrom-Json
}

function Save-Json([string]$path, $obj) {
    $tmp = $path + '.tmp'
    [IO.File]::WriteAllText($tmp, ($obj | ConvertTo-Json -Depth 6), (New-Object Text.UTF8Encoding $false))
    Move-Item -LiteralPath $tmp -Destination $path -Force
}

function Test-Admin {
    $p = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-EnvMap {
    # Папки пользователя записаны установщиком: служба работает от SYSTEM, у неё свои %APPDATA%.
    $c = Read-Json $ConfigFile
    $m = @{}
    foreach ($p in $c.env.PSObject.Properties) { $m[$p.Name] = [string]$p.Value }
    return $m
}

function Get-Rules { return Read-Json $AllowFile }

function Get-FileSha256([string]$path) {
    try { return (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash } catch { return $null }
}

function Invoke-Ssh([string]$remote, [string]$stdin) {
    # ssh.exe ключом службы; текст в stdin — байтами UTF-8 (PowerShell 5.1 иначе портит кириллицу).
    $psi = New-Object Diagnostics.ProcessStartInfo
    $psi.FileName = $SshExe
    $psi.Arguments = "-i `"$SshKey`" -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes " +
    "-o UserKnownHostsFile=`"$KnownHosts`" $Server $remote"
    $psi.UseShellExecute = $false
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = New-Object Text.UTF8Encoding $false
    $psi.CreateNoWindow = $true
    $p = [Diagnostics.Process]::Start($psi)
    if ($stdin) {
        $b = (New-Object Text.UTF8Encoding $false).GetBytes($stdin)
        $p.StandardInput.BaseStream.Write($b, 0, $b.Length)
    }
    $p.StandardInput.Close()
    $outTask = $p.StandardOutput.ReadToEndAsync()
    $errTask = $p.StandardError.ReadToEndAsync()
    if (-not $p.WaitForExit(30000)) { try { $p.Kill() } catch { }; return @{ Code = -1; Out = '' } }
    return @{ Code = $p.ExitCode; Out = $outTask.Result; Err = $errTask.Result }
}

function Send-Note([string]$text) {
    # Уведомление без кнопок — через очередь (уйдёт, когда сервер доступен).
    Add-Outbox $Outbox ('note-' + (Get-Date).ToString('yyyyMMddHHmmssfff')) $text
}

function Send-Pending {
    Send-Outbox $Outbox {
        param($name, $text)
        if ($name -like 'note-*') { $r = Invoke-Ssh 'bg-note' $text } else { $r = Invoke-Ssh "bg-alert $name" $text }
        return $r.Code -eq 0
    } | Out-Null
}

# ---------- процессы ----------

$script:SigCache = @{}

function Get-Signer([string]$path) {
    if (-not $path -or -not (Test-Path -LiteralPath $path)) { return $null }
    $key = $path + '|' + (Get-Item -LiteralPath $path).LastWriteTimeUtc.Ticks
    if ($script:SigCache.ContainsKey($key)) { return $script:SigCache[$key] }
    $s = $null
    try {
        $sig = Get-AuthenticodeSignature -LiteralPath $path
        if ($sig.Status -eq 'Valid') { $s = $sig.SignerCertificate.Subject }
    } catch { }
    $script:SigCache[$key] = $s
    return $s
}

function Get-ProcInfo([int]$procId) {
    $w = Get-CimInstance Win32_Process -Filter "ProcessId=$procId" -ErrorAction SilentlyContinue
    if (-not $w) { return $null }
    $orig = $null
    try { if ($w.ExecutablePath) { $orig = (Get-Item -LiteralPath $w.ExecutablePath).VersionInfo.OriginalFilename } } catch { }
    return @{ Pid = [int]$w.ProcessId; ParentPid = [int]$w.ParentProcessId; Name = [string]$w.Name; OriginalName = $orig
        Path = [string]$w.ExecutablePath; Signer = (Get-Signer $w.ExecutablePath); CommandLine = [string]$w.CommandLine
        Created = (Get-ProcStamp $w.CreationDate) }
}

function Get-Chain($proc) {
    # Пойманный и его родители (родитель должен быть старше ребёнка — иначе PID уже чужой).
    $chain = @($proc)
    $cur = $proc
    for ($i = 0; $i -lt 12; $i++) {
        if ($cur.ParentPid -le 4) { break }
        $par = Get-ProcInfo $cur.ParentPid
        if (-not $par -or ($cur.Created -gt 0 -and $par.Created -gt $cur.Created)) { break }
        $chain += $par
        $cur = $par
    }
    return $chain
}

function Get-Descendants([int[]]$roots) {
    $all = @(Get-CimInstance Win32_Process)
    $seen = @{}
    $queue = New-Object Collections.Queue
    foreach ($r in $roots) { $queue.Enqueue($r) }
    while ($queue.Count) {
        $p = $queue.Dequeue()
        foreach ($c in $all) {
            if ($c.ParentProcessId -eq $p -and -not $seen.ContainsKey([int]$c.ProcessId) -and $roots -notcontains [int]$c.ProcessId) {
                $seen[[int]$c.ProcessId] = @{ Pid = [int]$c.ProcessId; Created = (Get-ProcStamp $c.CreationDate); Name = [string]$c.Name }
                $queue.Enqueue([int]$c.ProcessId)
            }
        }
    }
    return @($seen.Values)
}

function Test-SameProcess($rec) {
    # Тот ли это ещё процесс (PID мог достаться другому).
    $w = Get-CimInstance Win32_Process -Filter "ProcessId=$($rec.Pid)" -ErrorAction SilentlyContinue
    if (-not $w) { return $false }
    if (-not $rec.Created) { return $true }
    return (Get-ProcStamp $w.CreationDate) -eq [long]$rec.Created
}

function Get-ProtectedDirs {
    return @($env:SystemRoot, $env:ProgramFiles, ${env:ProgramFiles(x86)}, $Data, $PSScriptRoot) | Where-Object { $_ }
}

function Test-SystemPath([string]$path) {
    if (-not $path) { return $true }
    if (Test-UnderDir $path $env:SystemRoot) { return $true }
    return Test-ScriptHost @{ Name = [IO.Path]::GetFileName($path) }
}

# ---------- приманки ----------

function Set-BaitAcl([string]$path, [string]$ownerSid) {
    $acl = Get-Acl -LiteralPath $path -Audit
    $everyone = New-Object Security.Principal.SecurityIdentifier('S-1-1-0')
    $rule = New-Object Security.AccessControl.FileSystemAuditRule($everyone, 'ReadData', 'None', 'None', 'Success')
    $acl.AddAuditRule($rule)
    if ($ownerSid) { $acl.SetOwner((New-Object Security.Principal.SecurityIdentifier($ownerSid))) }
    Set-Acl -LiteralPath $path -AclObject $acl
}

function Write-Bait([string]$path, [string]$kind, [string]$ownerSid) {
    $dir = Split-Path $path -Parent
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    [IO.File]::WriteAllText($path, (Get-BaitContent $kind), (New-Object Text.UTF8Encoding $false))
    (Get-Item -LiteralPath $path).LastWriteTime = (Get-Date).AddDays(-(Get-Random -Minimum 40 -Maximum 400))
    Set-BaitAcl $path $ownerSid
    return Get-FileSha256 $path
}

function Invoke-Plant {
    # «Файловая система» — по GUID, чтобы не зависеть от языка Windows.
    & auditpol.exe /set /subcategory:'{0CCE921D-69AE-11D9-BED3-505054503030}' /success:enable | Out-Null
    $envmap = Get-EnvMap
    $sid = (Read-Json $ConfigFile).sid
    $planted = @{}
    $old = Read-Json $PlantedFile
    if ($old) { foreach ($p in $old.PSObject.Properties) { $planted[$p.Name] = $p.Value } }
    foreach ($b in (Read-Json $BaitsFile)) {
        $path = Expand-BaitPath $b.path $envmap
        if (-not $path -or $planted.ContainsKey($path)) { continue }
        if (-not (Test-BaitPlaceable $b $envmap)) { Write-BgLog "пропуск (занято или OneDrive): $path"; continue }
        try {
            $hash = Write-Bait $path $b.kind $sid
            $planted[$path] = @{ kind = $b.kind; sha256 = $hash; skip_if = (Expand-BaitPath $b.skip_if $envmap) }
            Write-BgLog "приманка: $path"
        } catch { Write-BgLog "не смог положить приманку $path : $_" }
    }
    Save-Json $PlantedFile $planted
    Write-BgLog ("приманок: " + $planted.Count)
}

function Get-Planted {
    $h = @{}
    $o = Read-Json $PlantedFile
    if ($o) { foreach ($p in $o.PSObject.Properties) { $h[$p.Name] = $p.Value } }
    return $h
}

function Repair-Baits($planted) {
    # Приманку удалили или переписали — вернуть и сообщить.
    $sid = (Read-Json $ConfigFile).sid
    $ours = @($planted.Keys)
    foreach ($path in @($planted.Keys)) {
        $b = $planted[$path]
        # Программу поставили позже, и её папка теперь настоящая — приманку снять, а не воевать с программой.
        if ($b.skip_if -and $b.skip_if -ne $path -and (Test-BaitRetired $b.skip_if $ours)) {
            if ((Test-Path -LiteralPath $path) -and (Get-FileSha256 $path) -eq $b.sha256) { Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue }
            $planted.Remove($path)
            Write-BgLog "приманка снята (в папке появилась настоящая программа): $path"
            Send-Note "🪤 Baitguard (ПК): в $($b.skip_if) появилась настоящая программа — приманку $path убрал."
            continue
        }
        if ((Test-Path -LiteralPath $path) -and (Get-FileSha256 $path) -eq $b.sha256) { continue }
        try {
            $b.sha256 = Write-Bait $path $b.kind $sid
            Write-BgLog "приманку вернул: $path"
            if (Test-LearnReportDue $script:RepairSeen $path (Get-Date)) {
                Send-Note "🪤 Baitguard (ПК): приманку удалили или изменили — вернул на место.`n$path"
            }
        } catch { Write-BgLog "не смог вернуть $path : $_" }
    }
    Save-Json $PlantedFile $planted
}

# ---------- поймали ----------

$script:Handled = @{}      # pid|время запуска → id инцидента (одно открытие — один инцидент)
$script:LearnSeen = @{}
$script:RepairSeen = @{}

function Invoke-Catch([int]$procId, [string]$procName, [string]$bait) {
    if ($procId -eq $PID) { return }
    $proc = Get-ProcInfo $procId
    if (-not $proc) { $proc = @{ Pid = $procId; ParentPid = 0; Name = [IO.Path]::GetFileName($procName); Path = $procName; Signer = (Get-Signer $procName); CommandLine = ''; Created = [long]0 } }
    $key = "$procId|$($proc.Created)"
    if ($script:Handled.ContainsKey($key)) { return }
    $rules = Get-Rules
    if (Test-Allowed $proc $rules) { return }
    $script:Handled[$key] = $true
    $mode = Get-Mode $ModeFile (Get-Date)
    $chain = @(Get-Chain $proc)
    $parents = @($chain | Select-Object -Skip 1 | ForEach-Object { $_.Name })
    $id = New-IncidentId (Get-Date) $procId
    $inc = [ordered]@{ Id = $id; Time = (Get-Date).ToString('s'); Status = 'containing'; Mode = $mode; Bait = $bait
        Pid = $procId; Name = $proc.Name; Path = $proc.Path; Signer = $proc.Signer; Sha256 = (Get-FileSha256 $proc.Path)
        CommandLine = $proc.CommandLine; Parents = $parents; Frozen = 0; FrozenProcs = @(); FirewallPaths = @()
        Script = $null; ScriptSha256 = $null; Connections = @(); Files = @(); Autoruns = @()
    }
    if ($mode -eq 'learn') {
        if (Test-LearnReportDue $script:LearnSeen ([string]$proc.Path) (Get-Date)) { Send-Note (Format-Alert $inc 'learn') }
        Write-BgLog "обучение: попался бы $($proc.Path) ($bait)"
        return
    }
    $dir = Join-Path $IncDir $id
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    $file = Join-Path $dir 'incident.json'
    Save-Json $file $inc                       # запись есть, даже если дальше что-то упадёт

    try {
    # 1. Заморозка: пойманный, корень атаки и все их потомки.
    $root = @(Get-AttackRoot $chain $rules)
    $targets = @($root | ForEach-Object { @{ Pid = $_.Pid; Created = $_.Created; Name = $_.Name } })
    $targets += @(Get-Descendants @($root | ForEach-Object { [int]$_.Pid }))
    foreach ($t in $targets) {
        if ($t.Pid -eq $PID) { continue }
        if ([BgNative]::Suspend([int]$t.Pid)) { $inc.FrozenProcs += $t }
    }
    $inc.Frozen = @($inc.FrozenProcs).Count

    # 2. Сеть: правило брандмауэра на путь программы (не для системных — их только морозим).
    foreach ($p in $root) {
        if ((Test-SystemPath $p.Path) -or ($inc.FirewallPaths -contains $p.Path)) { continue }
        try {
            New-NetFirewallRule -DisplayName "Baitguard $id" -Direction Outbound -Program $p.Path -Action Block | Out-Null
            New-NetFirewallRule -DisplayName "Baitguard $id" -Direction Inbound -Program $p.Path -Action Block | Out-Null
            $inc.FirewallPaths += $p.Path
        } catch { Write-BgLog "брандмауэр: $_" }
    }

    # 3. Улики.
    foreach ($p in $root) {
        if (Test-ScriptHost $p) {
            $s = Get-ScriptFromCommandLine $p.CommandLine
            if ($s -and (Test-ScriptRemovable $s (Get-ProtectedDirs)) -and (Test-Path -LiteralPath $s)) { $inc.Script = $s; $inc.ScriptSha256 = Get-FileSha256 $s; break }
        }
    }
    try {
        $pids = @($targets | ForEach-Object { [int]$_.Pid })
        $inc.Connections = @(Get-NetTCPConnection -ErrorAction SilentlyContinue | Where-Object { $pids -contains $_.OwningProcess } |
            ForEach-Object { "$($_.OwningProcess) $($_.LocalAddress):$($_.LocalPort) → $($_.RemoteAddress):$($_.RemotePort) $($_.State)" })
    } catch { }
    } catch { Write-BgLog "сдерживание $id не до конца: $_" }
    finally {
        # Что бы ни упало выше — запись, сообщение и кнопки должны быть (иначе замороженное висит молча).
        $inc.Chain = @($chain | ForEach-Object { @{ Pid = $_.Pid; Name = $_.Name; OriginalName = $_.OriginalName; Path = $_.Path; Signer = $_.Signer; CommandLine = $_.CommandLine } })
        $inc.Status = 'frozen'
        try { Save-Json $file $inc } catch { Write-BgLog "запись $id : $_" }
        Add-Outbox $Outbox $id (Format-Alert $inc 'enforce')
    }

    # 4. Сообщение: в Telegram с кнопками (через очередь), окно покажет агент.
    try { Send-Pending } catch { Write-BgLog "очередь: $_" }
    Write-BgLog "ПОЙМАН $($proc.Path) у приманки $bait → $id, заморожено $($inc.Frozen)"
}

# ---------- решения ----------

function Get-Incident([string]$incId) {
    if (-not (Test-IncidentId $incId)) { throw "неверный id: $incId" }
    $f = Join-Path (Join-Path $IncDir $incId) 'incident.json'
    $inc = Read-Json $f
    if (-not $inc) { throw "нет инцидента $incId" }
    return $inc
}

function Save-Incident($inc) { Save-Json (Join-Path (Join-Path $IncDir $inc.Id) 'incident.json') $inc }

function Remove-FirewallRules([string]$incId) {
    Get-NetFirewallRule -DisplayName "Baitguard $incId" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
}

function Find-Autoruns([string[]]$paths, $sid) {
    $hits = @()
    $keys = @('HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run', 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce',
        'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run')
    if ($sid) { $keys += "Registry::HKEY_USERS\$sid\Software\Microsoft\Windows\CurrentVersion\Run"; $keys += "Registry::HKEY_USERS\$sid\Software\Microsoft\Windows\CurrentVersion\RunOnce" }
    foreach ($k in $keys) {
        $item = Get-ItemProperty -Path $k -ErrorAction SilentlyContinue
        if (-not $item) { continue }
        foreach ($p in $item.PSObject.Properties) {
            foreach ($x in $paths) { if ($x -and ([string]$p.Value).IndexOf($x, [StringComparison]::OrdinalIgnoreCase) -ge 0) { $hits += "реестр $k → $($p.Name)" } }
        }
    }
    foreach ($t in @(Get-ScheduledTask -ErrorAction SilentlyContinue)) {
        $acts = (@($t.Actions) | ForEach-Object { "$($_.Execute) $($_.Arguments)" }) -join ' '
        foreach ($x in $paths) { if ($x -and $acts.IndexOf($x, [StringComparison]::OrdinalIgnoreCase) -ge 0) { $hits += "задание $($t.TaskPath)$($t.TaskName)" } }
    }
    return @($hits | Select-Object -Unique)
}

function Invoke-Decision([string]$incId, [string]$action) {
    $inc = Get-Incident $incId
    $rules = Get-Rules
    switch ($action) {
        { $_ -in 'quarantine', 'delete' } {
            if ($inc.Status -ne 'frozen') { throw "инцидент $incId уже: $($inc.Status)" }
            foreach ($t in @($inc.FrozenProcs)) {
                if (Test-SameProcess $t) { Stop-Process -Id $t.Pid -Force -ErrorAction SilentlyContinue }
            }
            Start-Sleep -Milliseconds 500
            # Что убрать: программу (если она не системная и не от разрешённого издателя) и скрипт.
            $files = @()
            foreach ($c in @($inc.Chain)) {
                if (-not $c.Path -or (Test-SystemPath $c.Path) -or (Test-Allowed $c $rules)) { continue }
                if (@($inc.FrozenProcs | ForEach-Object { $_.Pid }) -notcontains $c.Pid) { continue }
                $files += $c.Path
            }
            if ($inc.Script -and (Test-ScriptRemovable $inc.Script (Get-ProtectedDirs))) { $files += $inc.Script }
            $files = @($files | Select-Object -Unique | Where-Object { Test-Path -LiteralPath $_ })
            $inc.Autoruns = Find-Autoruns $files (Read-Json $ConfigFile).sid
            $moved = @()
            $failed = @()
            $q = Join-Path $QDir $incId
            if ($action -eq 'quarantine') {
                New-Item -ItemType Directory -Path $q -Force | Out-Null
                Set-SystemOnlyAcl $q
            }
            try {
                $n = 0
                foreach ($f in $files) {
                    $n++
                    try {
                        if ($action -eq 'quarantine') {
                            $dst = Join-Path $q ("$n-" + [IO.Path]::GetFileName($f) + '.quarantine')
                            Move-Item -LiteralPath $f -Destination $dst -Force
                            $moved += @{ From = $f; To = $dst }
                        } else {
                            Remove-Item -LiteralPath $f -Force
                            $moved += @{ From = $f; To = $null }
                        }
                    } catch { $failed += "$f — $($_.Exception.Message)" }
                }
            } finally {
                # Перенесённое записать сразу — иначе restore не найдёт файлы.
                if ($action -eq 'quarantine') { Save-Json (Join-Path $q 'files.json') $moved }
                $inc.Files = $moved
                $inc.Status = "done-$action"
                Save-Incident $inc
            }
            if ($failed.Count) {
                $msg = "🪤 Baitguard (ПК): $action для $incId — не все файлы:`n" + ($failed -join "`n")
                Write-BgLog $msg
                Send-Note $msg
            }
        }
        'release' {
            foreach ($t in @($inc.FrozenProcs)) { if (Test-SameProcess $t) { [BgNative]::Resume([int]$t.Pid) | Out-Null } }
            Remove-FirewallRules $incId
            if ($Trust -and $inc.Path) {
                $a = Get-Rules
                if (@($a.paths) -notcontains $inc.Path) { $a.paths = @($a.paths) + $inc.Path; Save-Json $AllowFile $a }
            }
            $inc.Status = 'done-release'
        }
        'restore' {
            foreach ($m in @($inc.Files)) {
                if ($m.To -and (Test-Path -LiteralPath $m.To)) { Move-Item -LiteralPath $m.To -Destination $m.From -Force }
            }
            Remove-FirewallRules $incId
            $inc.Status = 'done-restore'
        }
        default { throw "неизвестное решение: $action" }
    }
    Save-Incident $inc
    Write-BgLog "решение $action для $incId выполнено"
    return $inc
}

function Set-SystemOnlyAcl([string]$path) {
    # Карантин: SYSTEM и администраторы (вернуть файл через UAC), пользователю и ворам — ничего.
    $acl = New-Object Security.AccessControl.DirectorySecurity
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($sid in 'S-1-5-18', 'S-1-5-32-544') {
        $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule(
                    (New-Object Security.Principal.SecurityIdentifier($sid)), 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')))
    }
    Set-Acl -LiteralPath $path -AclObject $acl
}

# ---------- каждые 30 секунд ----------

function Invoke-Tick($planted) {
    try { Repair-Baits $planted } catch { Write-BgLog "приманки: $_" }
    try { Send-Pending } catch { Write-BgLog "очередь: $_" }
    $serverOk = $false
    # Очередь не ушла — сервер недоступен: не ждать ещё один таймаут на решениях (служба в это время не видит событий).
    $stuck = @(Get-ChildItem $Outbox -Filter '*.txt' -ErrorAction SilentlyContinue).Count -gt 0
    if (-not $stuck) { try {
        $r = Invoke-Ssh 'bg-decisions' $null
        if ($r.Code -eq 0) {
            $serverOk = $true
            foreach ($d in (ConvertFrom-Decisions $r.Out)) {
                try {
                    $inc = Get-Incident $d.Id
                    if ($inc.Status -eq 'frozen' -or ($d.Action -eq 'restore' -and $inc.Status -eq 'done-quarantine')) { Invoke-Decision $d.Id $d.Action | Out-Null }
                    else { Write-BgLog "решение $($d.Action) для $($d.Id) пропущено: уже $($inc.Status)" }
                } catch { Write-BgLog "решение $($d.Id): $_" }
                Invoke-Ssh "bg-done $($d.Id)" $null | Out-Null   # неизвестный или закрытый id — тоже забыть
            }
        }
    } catch { Write-BgLog "сервер: $_" } }
    # Карантин старше 30 дней — удалить.
    foreach ($q in @(Get-ChildItem $QDir -Directory -ErrorAction SilentlyContinue)) {
        if ($q.CreationTime -lt (Get-Date).AddDays(-$QuarantineDays)) { Remove-Item $q.FullName -Recurse -Force -ErrorAction SilentlyContinue }
    }
    $open = @(Get-ChildItem $IncDir -Directory -ErrorAction SilentlyContinue | Where-Object {
            $i = Read-Json (Join-Path $_.FullName 'incident.json'); $i -and $i.Status -eq 'frozen' })
    Save-Json $StatusFile ([ordered]@{ updated = (Get-Date).ToString('s'); mode = (Get-Mode $ModeFile (Get-Date))
            baits = $planted.Count; frozen = $open.Count; outbox = @(Get-ChildItem $Outbox -ErrorAction SilentlyContinue).Count
            server = $serverOk })
}

function Invoke-Run {
    Invoke-Plant
    $planted = Get-Planted
    $baitSet = @{}
    foreach ($k in $planted.Keys) { $baitSet[$k.ToLowerInvariant()] = $k }
    $query = New-Object Diagnostics.Eventing.Reader.EventLogQuery('Security', [Diagnostics.Eventing.Reader.PathType]::LogName, '*[System[EventID=4663]]')
    $watcher = New-Object Diagnostics.Eventing.Reader.EventLogWatcher($query)
    Register-ObjectEvent -InputObject $watcher -EventName EventRecordWritten -SourceIdentifier 'bg4663' | Out-Null
    $watcher.Enabled = $true
    Write-BgLog "служба запущена, режим $(Get-Mode $ModeFile (Get-Date)), приманок $($planted.Count)"
    $next = Get-Date
    while ($true) {
        $ev = Wait-Event -SourceIdentifier 'bg4663' -Timeout 1
        while ($ev) {
            Remove-Event -EventIdentifier $ev.EventIdentifier
            try {
                $rec = $ev.SourceEventArgs.EventRecord
                if ($rec) {
                    # 4663: 6 — ObjectName, 10 — ProcessId, 11 — ProcessName.
                    $obj = [string]$rec.Properties[6].Value
                    $bait = $baitSet[$obj.ToLowerInvariant()]
                    if ($bait) {
                        $pv = $rec.Properties[10].Value
                        if ($pv -is [string]) { $procId = [Convert]::ToInt32($pv, 16) } else { $procId = [int]$pv }
                        if ($procId -ne $PID) { Invoke-Catch $procId ([string]$rec.Properties[11].Value) $bait }
                    }
                }
            } catch { Write-BgLog "событие: $_" }
            $ev = Get-Event -SourceIdentifier 'bg4663' -ErrorAction SilentlyContinue | Select-Object -First 1
        }
        if ((Get-Date) -ge $next) {
            Invoke-Tick $planted
            $next = (Get-Date).AddSeconds(30)
        }
    }
}

# ---------- окно для пользователя ----------

function Invoke-Agent {
    Add-Type -AssemblyName System.Windows.Forms, System.Drawing
    $seenFile = Join-Path $env:LOCALAPPDATA 'Baitguard\seen.txt'
    New-Item -ItemType Directory -Path (Split-Path $seenFile) -Force | Out-Null
    while ($true) {
        $seen = @()
        if (Test-Path $seenFile) { $seen = @(Get-Content $seenFile) }
        foreach ($d in @(Get-ChildItem $IncDir -Directory -ErrorAction SilentlyContinue | Sort-Object Name)) {
            if ($seen -contains $d.Name) { continue }
            $inc = Read-Json (Join-Path $d.FullName 'incident.json')
            if (-not $inc -or $inc.Status -ne 'frozen') { continue }
            Add-Content $seenFile $d.Name
            $choice = Show-AlertWindow (Format-Alert $inc 'enforce')
            if ($choice) {
                Start-Process powershell.exe -Verb RunAs -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass',
                    '-File', "`"$PSCommandPath`"", $choice, $inc.Id) -ErrorAction SilentlyContinue
            }
        }
        Start-Sleep -Seconds 5
    }
}

function Show-AlertWindow([string]$text) {
    $f = New-Object Windows.Forms.Form
    $f.Text = 'Baitguard — программа-вор заморожена'
    $f.TopMost = $true
    $f.StartPosition = 'CenterScreen'
    $f.FormBorderStyle = 'FixedDialog'
    $f.MaximizeBox = $false
    $f.ClientSize = New-Object Drawing.Size(560, 300)
    $f.BackColor = [Drawing.Color]::FromArgb(32, 33, 36)
    $l = New-Object Windows.Forms.Label
    $l.Text = $text + "`n`nКнопка попросит подтверждение администратора."
    $l.ForeColor = [Drawing.Color]::White
    $l.Font = New-Object Drawing.Font('Segoe UI', 10)
    $l.SetBounds(16, 12, 528, 226)
    $f.Controls.Add($l)
    $script:choice = $null
    $x = 16
    foreach ($b in @(@('В карантин', 'quarantine'), @('Удалить', 'delete'), @('Отпустить', 'release'), @('Позже', $null))) {
        $btn = New-Object Windows.Forms.Button
        $btn.Text = $b[0]
        $btn.Tag = $b[1]
        $btn.SetBounds($x, 250, 124, 34)
        $btn.FlatStyle = 'Flat'
        $btn.ForeColor = [Drawing.Color]::FromArgb(255, 183, 77)
        $btn.Add_Click({ $script:choice = $this.Tag; $this.FindForm().Close() })
        $f.Controls.Add($btn)
        $x += 132
    }
    [void]$f.ShowDialog()
    return $script:choice
}

# ---------- безопасный тест ----------

function Invoke-TestThief {
    # Копия powershell.exe под другим именем без подписи в %TEMP% читает приманку и ждёт 2 минуты.
    # Запуск через WMI — родителем будет WmiPrvSE, а не ваша консоль (её не заморозит).
    $bait = @((Get-Planted).Keys)[0]
    if (-not $bait) { throw 'приманок нет — сначала plant' }
    $thief = Join-Path $env:TEMP 'bg-thief.exe'
    Copy-Item (Join-Path $PSHOME 'powershell.exe') $thief -Force
    $cmd = "`"$thief`" -NoProfile -Command `"[IO.File]::ReadAllText('$bait') | Out-Null; Start-Sleep 120`""
    $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmd }
    Write-Host "«вор» запущен (PID $($r.ProcessId)), читает $bait. Смотрите: baitguard.ps1 list, окно, Telegram."
}

# ---------- команды ----------

function Assert-Admin { if (-not (Test-Admin)) { throw 'нужны права администратора' } }

switch ($Command) {
    'run' { Assert-Admin; Invoke-Run }
    'plant' { Assert-Admin; Invoke-Plant }
    'mode' {
        Assert-Admin
        if ($Id -notin 'learn', 'enforce') { throw 'mode learn|enforce [-Days N]' }
        Set-Mode $ModeFile $Id $Days (Get-Date)
        Write-Host "режим: $(Get-Mode $ModeFile (Get-Date))"
    }
    'list' {
        foreach ($d in @(Get-ChildItem $IncDir -Directory -ErrorAction SilentlyContinue | Sort-Object Name)) {
            $i = Read-Json (Join-Path $d.FullName 'incident.json')
            if ($i) { '{0}  {1,-16} {2}  ({3})' -f $i.Id, $i.Status, $i.Path, $i.Bait }
        }
    }
    { $_ -in 'quarantine', 'delete', 'release', 'restore' } {
        Assert-Admin
        $inc = Invoke-Decision $Id $Command
        Write-Host "$($inc.Id): $($inc.Status)"
        if (@($inc.Autoruns).Count) { Write-Host ("Автозапуск этой программы (проверьте и удалите сами):`n  " + (@($inc.Autoruns) -join "`n  ")) }
    }
    'agent' { Invoke-Agent }
    'test-thief' { Invoke-TestThief }
    default { Get-Content $PSCommandPath -TotalCount 12 | Select-Object -Skip 2 | ForEach-Object { $_.TrimStart('# ') } }
}
