# Тесты логики Baitguard для Windows без WinAPI. Запуск на сервере:
#   pwsh -NoProfile -Command "Invoke-Pester security/baitguard/windows/tests -Output Detailed"
BeforeAll {
    . (Join-Path $PSScriptRoot '..' 'bg-core.ps1')
    $rules = Get-Content (Join-Path $PSScriptRoot '..' 'allow.json') -Raw | ConvertFrom-Json
    function P($name, $path, $signer, $procId = 100, $ppid = 1) {
        @{ Pid = $procId; ParentPid = $ppid; Name = $name; Path = $path; Signer = $signer; CommandLine = $path }
    }
    $msWin = 'CN=Microsoft Windows, O=Microsoft Corporation, L=Redmond, S=Washington, C=US'
    $google = 'CN=Google LLC, O=Google LLC, L=Mountain View, S=California, C=US'
}

Describe 'Test-Allowed' {
    It 'разрешает подписанный Google Chrome' {
        Test-Allowed (P 'chrome.exe' 'C:\Program Files\Google\Chrome\Application\chrome.exe' $google) $rules | Should -BeTrue
    }
    It 'не разрешает powershell даже с подписью Microsoft' {
        Test-Allowed (P 'powershell.exe' 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe' $msWin) $rules | Should -BeFalse
    }
    It 'не разрешает python, node и rundll32 по подписи' {
        foreach ($n in 'python.exe', 'node.exe', 'rundll32.exe', 'mshta.exe') {
            Test-Allowed (P $n "C:\x\$n" $msWin) $rules | Should -BeFalse
        }
    }
    It 'разрешает Защитник по пути' {
        Test-Allowed (P 'MsMpEng.exe' 'C:\ProgramData\Microsoft\Windows Defender\Platform\4.18.1\MsMpEng.exe' $null) $rules | Should -BeTrue
    }
    It 'путь сравнивается без учёта регистра' {
        Test-Allowed (P 'explorer.exe' 'c:\windows\EXPLORER.EXE' $null) $rules | Should -BeTrue
    }
    It 'не разрешает неподписанную программу из Temp' {
        Test-Allowed (P 'x.exe' 'C:\Users\u\AppData\Local\Temp\x.exe' $null) $rules | Should -BeFalse
    }
    It 'не разрешает процесс без пути' {
        Test-Allowed (P 'x.exe' $null $null) $rules | Should -BeFalse
    }
    It 'подпись-подделка с похожим именем не проходит' {
        Test-Allowed (P 'x.exe' 'C:\t\x.exe' 'CN=Google LLC Fake Ltd, O=Evil') $rules | Should -BeFalse
    }
}

Describe 'Test-ScriptHost' {
    It 'узнаёт хосты скриптов' {
        Test-ScriptHost (P 'PowerShell.EXE' 'C:\w\powershell.exe' $msWin) | Should -BeTrue
        Test-ScriptHost (P 'pythonw.exe' 'C:\p\pythonw.exe' $null) | Should -BeTrue
        Test-ScriptHost (P 'chrome.exe' 'C:\c\chrome.exe' $google) | Should -BeFalse
    }
}

Describe 'Get-AttackRoot' {
    It 'неподписанный вор, запущенный из cmd, — замораживаются оба, explorer нет' {
        $chain = @((P 'stealer.exe' 'C:\t\stealer.exe' $null 10 11), (P 'cmd.exe' 'C:\Windows\System32\cmd.exe' $msWin 11 12),
            (P 'explorer.exe' 'C:\Windows\explorer.exe' $msWin 12 4))
        (Get-AttackRoot $chain $rules | ForEach-Object { $_.Name }) | Should -Be @('stealer.exe', 'cmd.exe')
    }
    It 'запущенный из Steam — только сам вор' {
        $chain = @((P 'stealer.exe' 'C:\t\stealer.exe' $null 10 11), (P 'steam.exe' 'C:\Program Files (x86)\Steam\steam.exe' 'CN=Valve Corp.' 11 12))
        @(Get-AttackRoot $chain $rules).Count | Should -Be 1
    }
    It 'чит → python → вор: все трое' {
        $chain = @((P 'stealer.exe' 'C:\t\s.exe' $null 10 11), (P 'python.exe' 'C:\py\python.exe' $null 11 12),
            (P 'cheat.exe' 'C:\Users\u\Downloads\cheat.exe' $null 12 13), (P 'explorer.exe' 'C:\Windows\explorer.exe' $msWin 13 4))
        (Get-AttackRoot $chain $rules | ForEach-Object { $_.Name }) | Should -Be @('stealer.exe', 'python.exe', 'cheat.exe')
    }
    It 'родитель — подписанная обычная программа: не поднимаемся' {
        $chain = @((P 'stealer.exe' 'C:\t\s.exe' $null 10 11), (P 'chrome.exe' 'C:\c\chrome.exe' $google 11 12))
        @(Get-AttackRoot $chain $rules).Count | Should -Be 1
    }
    It 'Claude и службы Windows не замораживаются' {
        foreach ($stop in 'claude.exe', 'services.exe', 'svchost.exe', 'wininit.exe') {
            $chain = @((P 'stealer.exe' 'C:\t\s.exe' $null 10 11), (P $stop "C:\z\$stop" $null 11 12))
            @(Get-AttackRoot $chain $rules).Count | Should -Be 1
        }
    }
    It 'пустая цепочка — пусто' {
        @(Get-AttackRoot @() $rules).Count | Should -Be 0
    }
}
