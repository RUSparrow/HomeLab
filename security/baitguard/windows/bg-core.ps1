# Baitguard для Windows — логика без вызовов WinAPI (тестируется Pester на сервере).
# Только PowerShell 5.1: без ??, ?., тернарного оператора и ConvertFrom-Json -AsHashtable.
# Процесс — hashtable @{Pid; ParentPid; Name; Path; Signer; CommandLine}; Signer — Subject подписи или $null.

$script:ScriptHosts = @('powershell', 'pwsh', 'powershell_ise', 'cmd', 'wscript', 'cscript', 'mshta',
    'rundll32', 'regsvr32', 'python', 'pythonw', 'node', 'java', 'javaw', 'bash', 'wsl')
$script:StopNames = @('explorer.exe', 'services.exe', 'svchost.exe', 'wininit.exe', 'winlogon.exe',
    'steam.exe', 'claude.exe')

function Get-SignerName([string]$subject) {
    # 'CN=Google LLC, O=…' → 'Google LLC'; 'CN="AMD, Inc.", O=…' → 'AMD, Inc.'
    if (-not $subject) { return $null }
    if ($subject -match '^CN="([^"]+)"') { return $Matches[1] }
    if ($subject -match '^CN=([^,]+)') { return $Matches[1].Trim() }
    return $null
}

function Test-ScriptHost($proc) {
    if (-not $proc.Name) { return $false }
    $n = [IO.Path]::GetFileNameWithoutExtension([string]$proc.Name).ToLowerInvariant()
    return $script:ScriptHosts -contains $n
}

function Test-Allowed($proc, $rules) {
    $path = [string]$proc.Path
    if (-not $path) { return $false }
    foreach ($pat in @($rules.paths)) {
        if ($path -like $pat) { return $true }
    }
    if (Test-ScriptHost $proc) { return $false }
    $signer = Get-SignerName $proc.Signer
    if (-not $signer) { return $false }
    return @($rules.signers) -contains $signer
}

function Get-AttackRoot($chain, $rules) {
    # chain[0] — пойманный, дальше родители. Возвращает, кого заморозить: пойманного и родителей,
    # пока они хосты скриптов или неподписанные; стоп на explorer/службах/Steam/Claude и разрешённых.
    $chain = @($chain)
    if ($chain.Count -eq 0) { return @() }
    $out = @($chain[0])
    for ($i = 1; $i -lt $chain.Count; $i++) {
        $p = $chain[$i]
        $name = ([string]$p.Name).ToLowerInvariant()
        if ($script:StopNames -contains $name) { break }
        if (Test-Allowed $p $rules) { break }
        if ((Test-ScriptHost $p) -or -not $p.Signer) { $out += $p; continue }
        break
    }
    return $out
}

# --- id, режим, решения ---

$script:IdPattern = '^pc-\d{8}-\d{6}-\d{1,7}$'
$script:Actions = @('quarantine', 'delete', 'release', 'restore')

function New-IncidentId([datetime]$t, [int]$procId) {
    return 'pc-' + $t.ToString('yyyyMMdd-HHmmss', [Globalization.CultureInfo]::InvariantCulture) + '-' + $procId
}

function Test-IncidentId([string]$id) { return [bool]($id -match $script:IdPattern) }

function Get-Mode([string]$file, [datetime]$now) {
    # Нет файла или он испорчен — защита (безопаснее, чем молча ничего не делать).
    try { $m = Get-Content $file -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop } catch { return 'enforce' }
    if ($m.mode -ne 'learn') { return 'enforce' }
    $until = $m.until
    if ($until -isnot [datetime]) {
        try { $until = [datetime]::Parse([string]$until, [Globalization.CultureInfo]::InvariantCulture) } catch { return 'enforce' }
    }
    if ($now -lt $until) { return 'learn' }
    return 'enforce'
}

function Set-Mode([string]$file, [string]$mode, [int]$days, [datetime]$now) {
    $o = @{ mode = $mode; until = $now.AddDays($days).ToString('s') }
    $o | ConvertTo-Json | Set-Content -Path $file -Encoding UTF8
}

function ConvertFrom-Decisions([string]$json) {
    # Ответ сервера bg-decisions: {"<id>": "quarantine"|"delete"|"release"} → @(@{Id; Action}).
    if (-not $json) { return @() }
    try { $o = $json | ConvertFrom-Json -ErrorAction Stop } catch { return @() }
    if ($o -isnot [psobject]) { return @() }
    $out = @()
    foreach ($p in $o.PSObject.Properties) {
        if ((Test-IncidentId $p.Name) -and ($script:Actions -contains [string]$p.Value)) {
            $out += @{ Id = $p.Name; Action = [string]$p.Value }
        }
    }
    return $out
}

# --- очередь сообщений на сервер ---

function Add-Outbox([string]$dir, [string]$id, [string]$text) {
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    [IO.File]::WriteAllText((Join-Path $dir "$id.txt"), $text, (New-Object Text.UTF8Encoding $false))
}

function Send-Outbox([string]$dir, [scriptblock]$send) {
    # $send($id, $text) → $true, если ушло. Ушедшее удаляется, остальное ждёт следующей попытки.
    if (-not (Test-Path $dir)) { return 0 }
    $n = 0
    foreach ($f in @(Get-ChildItem $dir -Filter '*.txt' | Sort-Object LastWriteTime)) {
        $id = [IO.Path]::GetFileNameWithoutExtension($f.Name)
        $text = [IO.File]::ReadAllText($f.FullName)
        $ok = $false
        try { $ok = [bool](& $send $id $text) } catch { $ok = $false }
        if ($ok) { Remove-Item $f.FullName -Force; $n++ }
    }
    return $n
}

# --- приманки ---

function Expand-BaitPath([string]$path, $envmap) {
    # %ИМЯ% → значение из $envmap; неизвестное имя — $null (такую приманку не класть).
    $out = $path
    foreach ($m in [regex]::Matches($path, '%(\w+)%')) {
        $v = $envmap[$m.Groups[1].Value]
        if (-not $v) { return $null }
        $out = $out.Replace($m.Value, [string]$v)
    }
    return $out
}

function Test-UnderDir([string]$path, [string]$dir) {
    if (-not $dir) { return $false }
    $d = $dir.TrimEnd('\', '/')
    return $path.StartsWith($d + '\', [StringComparison]::OrdinalIgnoreCase) -or
        $path.StartsWith($d + '/', [StringComparison]::OrdinalIgnoreCase)
}

function Test-BaitPlaceable($bait, $envmap) {
    $p = Expand-BaitPath $bait.path $envmap
    if (-not $p) { return $false }
    if (Test-UnderDir $p $envmap['OneDrive']) { return $false }
    if ($bait.skip_if) {
        $s = Expand-BaitPath $bait.skip_if $envmap
        if (-not $s -or (Test-Path -LiteralPath $s)) { return $false }
    }
    return $true
}

function Get-BaitContent([string]$kind) {
    # Подделки: похожи на настоящее, но ничего не открывают.
    switch ($kind) {
        'ssh' { return "-----BEGIN OPENSSH PRIVATE KEY-----`nb3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMwAAAAtzc2gtZW`nQyNTUxOQAAACBbYWl0Z3VhcmQtZmFrZS1rZXktZG8tbm90LXVzZS0wMDAwMDAwMAAAAJ`n-----END OPENSSH PRIVATE KEY-----`n" }
        'chrome-login' { return "SQLite format 3`0logins origin_url https://accounts.google.com username_value sparrow.backup@gmail.com password_value v10Bg7qW2mZ9fakeEnc" }
        'cookies' { return "SQLite format 3`0cookies host_key .discord.com name __dcfduid value 7e1bfake0c2a11ef host_key .steamcommunity.com name steamLoginSecure value 76561198000000000%7C%7CeyJfake" }
        'metamask' { return '{"KeyringController":{"vault":"{\"data\":\"Fq9bFAKEvAULTdata0000\",\"iv\":\"qL0fake==\",\"salt\":\"c2FsdGZha2U=\"}"}}' }
        'discord' { return '_https://discord.com' + [char]0 + 'tokenMTA4NjAwMDAwMDAwMDAwMDAwMA.GfAkE0.baitguard-fake-token-000000000000000' }
        'exodus' { return "SECO-v1`0exodus-wallet-seed`0fake-encrypted-blob-8c1f0e2d" }
        'electrum' { return '{"seed_version": 52, "wallet_type": "standard", "keystore": {"type": "bip32", "xprv": "xprv9s21ZrQH143K3fakefakefakeBaitguard000000000000000000000000000"}}' }
        'filezilla' { return "<?xml version=`"1.0`"?>`n<FileZilla3><Servers><Server><Host>ftp.spalab-backup.net</Host><Port>21</Port><User>admin</User><Pass encoding=`"base64`">UzNjcjN0LUJhY2t1cCE=</Pass></Server></Servers></FileZilla3>`n" }
        'passwords' { return "почта: sparrow.backup@gmail.com / Zxcv-2026-backup!`nsteam: sparrow_main / Gg7!steamFake`nбанк: 4000 0000 0000 0002 пин 7319`n" }
    }
    return $null
}

# --- сообщения ---

function Format-Alert($inc, [string]$mode) {
    $signer = Get-SignerName $inc.Signer
    if (-not $signer) { $signer = 'без подписи' }
    $lines = @()
    if ($mode -eq 'learn') {
        $lines += "🪤 Baitguard (ПК, обучение): попался бы $($inc.Name)"
        $lines += "Открыл приманку: $($inc.Bait)"
    } else {
        $lines += "🪤 Baitguard (ПК): $($inc.Name) открыл приманку $($inc.Bait)"
    }
    $lines += "Программа: $($inc.Path)"
    $lines += "Подпись: $signer"
    if (@($inc.Parents).Count) { $lines += 'Родители: ' + (@($inc.Parents) -join ' ← ') }
    if ($mode -ne 'learn') { $lines += "Заморожено: $($inc.Frozen), сеть отрезана." }
    $lines += "id: $($inc.Id)"
    return ($lines -join "`n")
}

function Test-LearnReportDue($state, [string]$path, [datetime]$now) {
    # Обучение: об одной и той же программе — не чаще раза в час.
    $last = $state[$path]
    if ($last -and ($now - $last).TotalMinutes -lt 60) { return $false }
    $state[$path] = $now
    return $true
}

function Get-ScriptFromCommandLine([string]$cmdline) {
    # Первый аргумент (не сама программа) с расширением скрипта — путь к скрипту хоста.
    if (-not $cmdline) { return $null }
    $exts = @('.ps1', '.psm1', '.py', '.pyw', '.js', '.jse', '.vbs', '.vbe', '.wsf', '.bat', '.cmd', '.hta', '.jar')
    $tokens = @([regex]::Matches($cmdline, '"([^"]*)"|(\S+)') | ForEach-Object {
            if ($_.Groups[1].Success) { $_.Groups[1].Value } else { $_.Groups[2].Value } })
    for ($i = 1; $i -lt $tokens.Count; $i++) {
        $ext = [IO.Path]::GetExtension($tokens[$i]).ToLowerInvariant()
        if ($exts -contains $ext) { return $tokens[$i] }
    }
    return $null
}
