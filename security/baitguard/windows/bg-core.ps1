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
