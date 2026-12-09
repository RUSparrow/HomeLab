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

Describe 'Id инцидента' {
    It 'формат pc-ГГГГММДД-ччммсс-pid и проверка' {
        $id = New-IncidentId ([datetime]'2026-12-09T15:30:12') 4321
        $id | Should -Be 'pc-20261209-153012-4321'
        Test-IncidentId $id | Should -BeTrue
        Test-IncidentId 'pc-1' | Should -BeFalse
        Test-IncidentId '..\pc-20261209-153012-1' | Should -BeFalse
    }
}

Describe 'Режим' {
    BeforeEach { $f = Join-Path $TestDrive 'mode.json'; Remove-Item $f -ErrorAction SilentlyContinue }
    It 'нет файла — защита' { Get-Mode $f (Get-Date) | Should -Be 'enforce' }
    It 'обучение до срока, потом защита' {
        Set-Mode $f 'learn' 14 ([datetime]'2026-12-09T12:00:00')
        Get-Mode $f ([datetime]'2026-12-22T12:00:00') | Should -Be 'learn'
        Get-Mode $f ([datetime]'2026-12-23T12:00:01') | Should -Be 'enforce'
    }
    It 'enforce записывается' {
        Set-Mode $f 'enforce' 0 (Get-Date)
        Get-Mode $f (Get-Date) | Should -Be 'enforce'
    }
    It 'битый файл — защита' {
        Set-Content $f 'не json'
        Get-Mode $f (Get-Date) | Should -Be 'enforce'
    }
}

Describe 'ConvertFrom-Decisions' {
    It 'берёт только правильные id и действия' {
        $d = @(ConvertFrom-Decisions '{"pc-20261209-153012-1":"delete","bad":"delete","pc-20261209-153012-2":"format"}')
        $d.Count | Should -Be 1
        $d[0].Id | Should -Be 'pc-20261209-153012-1'
        $d[0].Action | Should -Be 'delete'
    }
    It 'мусор — пусто' {
        @(ConvertFrom-Decisions 'not json').Count | Should -Be 0
        @(ConvertFrom-Decisions '').Count | Should -Be 0
        @(ConvertFrom-Decisions '{}').Count | Should -Be 0
    }
}

Describe 'Очередь сообщений' {
    BeforeEach { $dir = Join-Path $TestDrive ('o' + [guid]::NewGuid()) }
    It 'сервер недоступен — сообщение остаётся' {
        Add-Outbox $dir 'pc-20261209-153012-1' 'текст'
        Send-Outbox $dir { param($id, $text) throw 'нет сети' } | Should -Be 0
        Send-Outbox $dir { param($id, $text) $false } | Should -Be 0
        @(Get-ChildItem $dir).Count | Should -Be 1
    }
    It 'отправилось — файл убран, текст и id переданы' {
        Add-Outbox $dir 'pc-20261209-153012-1' 'вор пойман'
        $script:got = $null
        Send-Outbox $dir { param($id, $text) $script:got = "$id|$text"; $true } | Should -Be 1
        $script:got | Should -Be 'pc-20261209-153012-1|вор пойман'
        @(Get-ChildItem $dir).Count | Should -Be 0
    }
    It 'повтор того же id не дублирует' {
        Add-Outbox $dir 'pc-20261209-153012-1' 'a'
        Add-Outbox $dir 'pc-20261209-153012-1' 'b'
        @(Get-ChildItem $dir).Count | Should -Be 1
    }
}

Describe 'Приманки' {
    BeforeAll {
        $sep = [IO.Path]::DirectorySeparatorChar
        $envmap = @{ APPDATA = (Join-Path $TestDrive 'Roaming'); USERPROFILE = (Join-Path $TestDrive 'home');
            OneDrive = (Join-Path $TestDrive 'home' 'OneDrive') }
    }
    It 'раскрывает %APPDATA%' {
        Expand-BaitPath '%APPDATA%\x\y' $envmap | Should -Be ($envmap.APPDATA + '\x\y')
    }
    It 'неизвестная переменная — $null (приманку не класть)' {
        Expand-BaitPath '%NOPE%\x' $envmap | Should -BeNullOrEmpty
    }
    It 'папка настоящей программы есть — пропустить' {
        New-Item -ItemType Directory (Join-Path $TestDrive 'Roaming' 'Exodus') -Force | Out-Null
        Test-BaitPlaceable @{ path = "%APPDATA%${sep}Exodus${sep}exodus.wallet${sep}seed.seco"; kind = 'exodus'; skip_if = "%APPDATA%${sep}Exodus" } $envmap | Should -BeFalse
    }
    It 'путь в OneDrive — пропустить' {
        Test-BaitPlaceable @{ path = "%OneDrive%${sep}Desktop${sep}passwords.txt"; kind = 'passwords' } $envmap | Should -BeFalse
        Test-BaitPlaceable @{ path = "%USERPROFILE%${sep}OneDrive${sep}Documents${sep}passwords.txt"; kind = 'passwords' } $envmap | Should -BeFalse
    }
    It 'свободное место — класть' {
        Test-BaitPlaceable @{ path = "%USERPROFILE%${sep}.ssh${sep}id_ed25519_backup"; kind = 'ssh'; skip_if = "%APPDATA%${sep}NoSuchApp" } $envmap | Should -BeTrue
    }
    It 'у каждой приманки из baits.json есть содержимое' {
        $baits = Get-Content (Join-Path $PSScriptRoot '..' 'baits.json') -Raw | ConvertFrom-Json
        @($baits).Count | Should -BeGreaterOrEqual 9
        foreach ($b in $baits) { Get-BaitContent $b.kind | Should -Not -BeNullOrEmpty }
    }
}

Describe 'Format-Alert' {
    BeforeAll {
        $inc = @{ Id = 'pc-20261209-153012-4321'; Name = 'stealer.exe'; Path = 'C:\t\stealer.exe'; Signer = $null;
            Bait = 'C:\Users\u\.ssh\id_ed25519_backup'; Parents = @('cmd.exe', 'explorer.exe'); Frozen = 2 }
    }
    It 'защита: имя, приманка, id, заморожено' {
        $t = Format-Alert $inc 'enforce'
        $t | Should -Match 'stealer.exe'
        $t | Should -Match 'id_ed25519_backup'
        $t | Should -Match 'pc-20261209-153012-4321'
        $t | Should -Match 'Заморожено: 2'
        $t | Should -Match 'без подписи'
    }
    It 'обучение: «попался бы»' {
        (Format-Alert $inc 'learn') | Should -Match 'обучение.*попался бы stealer.exe'
    }
}

Describe 'Частота сообщений в обучении' {
    It 'не чаще раза в час на программу' {
        $st = @{}
        $t0 = [datetime]'2026-12-09T10:00:00'
        Test-LearnReportDue $st 'C:\a.exe' $t0 | Should -BeTrue
        Test-LearnReportDue $st 'C:\a.exe' $t0.AddMinutes(30) | Should -BeFalse
        Test-LearnReportDue $st 'C:\b.exe' $t0.AddMinutes(30) | Should -BeTrue
        Test-LearnReportDue $st 'C:\a.exe' $t0.AddMinutes(61) | Should -BeTrue
    }
}

Describe 'Совместимость с PowerShell 5.1' {
    It 'в коде для ПК нет синтаксиса PowerShell 7' {
        foreach ($f in Get-ChildItem (Join-Path $PSScriptRoot '..') -Filter *.ps1) {
            $src = (Get-Content $f.FullName | Where-Object { $_ -notmatch '^\s*#' }) -join "`n"
            $src | Should -Not -Match '-AsHashtable' -Because $f.Name
            $src | Should -Not -Match '\s\?\?\s' -Because $f.Name
            $src | Should -Not -Match '\?\.\w' -Because $f.Name
            $src | Should -Not -Match '\)\s\?\s.+\s:\s' -Because $f.Name
            $src | Should -Not -Match '-Parallel' -Because $f.Name
        }
    }
}

Describe 'Get-ScriptFromCommandLine' {
    It 'находит скрипт у хоста' {
        Get-ScriptFromCommandLine '"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe" -NoP -File "C:\Users\u\AppData\Local\Temp\a b.ps1" -x' | Should -Be 'C:\Users\u\AppData\Local\Temp\a b.ps1'
        Get-ScriptFromCommandLine 'python.exe C:\t\steal.py --all' | Should -Be 'C:\t\steal.py'
        Get-ScriptFromCommandLine 'wscript.exe //B C:\t\x.vbs' | Should -Be 'C:\t\x.vbs'
    }
    It 'нет скрипта — пусто' {
        Get-ScriptFromCommandLine 'cmd.exe /c dir' | Should -BeNullOrEmpty
        Get-ScriptFromCommandLine '' | Should -BeNullOrEmpty
    }
}

Describe 'Ревью: обход белого списка' {
    It 'C2: переименованная копия powershell (подпись Microsoft Windows) из Temp — хост скрипта, не разрешена' {
        $p = @{ Name = 'bg-thief.exe'; OriginalName = 'PowerShell.EXE'; Path = 'C:\Users\u\AppData\Local\Temp\bg-thief.exe'; Signer = $msWin }
        Test-ScriptHost $p | Should -BeTrue
        Test-Allowed $p $rules | Should -BeFalse
    }
    It 'C2: подпись «Microsoft Windows» действует только в папке Windows' {
        Test-Allowed (P 'x.exe' 'C:\Users\u\Downloads\x.exe' $msWin) $rules | Should -BeFalse
        Test-Allowed (P 'notepad.exe' 'C:\Windows\System32\notepad.exe' $msWin) $rules | Should -BeTrue
    }
    It 'I1: чужая программа в папке OneDrive пользователя не разрешена' {
        Test-Allowed (P 'upd.exe' 'C:\Users\u\AppData\Local\Microsoft\OneDrive\upd.exe' $null) $rules | Should -BeFalse
    }
    It 'I2: esentutl, curl, certutil, dotnet — как хосты скриптов' {
        foreach ($n in 'esentutl.exe', 'curl.exe', 'certutil.exe', 'dotnet.exe', 'msbuild.exe') {
            Test-Allowed (P $n "C:\Windows\System32\$n" $msWin) $rules | Should -BeFalse -Because $n
        }
    }
}

Describe 'Ревью: метка запуска процесса' {
    It 'C1: переживает JSON и не зависит от часового пояса' {
        $t = [datetime]::new(2026, 12, 9, 15, 30, 12, [DateTimeKind]::Local).AddTicks(1234567)
        $s = Get-ProcStamp $t
        $back = (@{ Created = $s } | ConvertTo-Json | ConvertFrom-Json).Created
        [long]$back | Should -Be $s
        Get-ProcStamp $t.ToUniversalTime() | Should -Be $s
        Get-ProcStamp $null | Should -Be 0
    }
}

Describe 'Ревью: очередь не тормозит без сервера' {
    It 'I6: после первой неудачи остальное не пробуем' {
        $dir = Join-Path $TestDrive 'ob6'
        Add-Outbox $dir 'pc-20261209-153012-1' 'a'
        Add-Outbox $dir 'pc-20261209-153012-2' 'b'
        $script:tries = 0
        Send-Outbox $dir { param($i, $t) $script:tries++; $false } | Should -Be 0
        $script:tries | Should -Be 1
    }
}

Describe 'Ревью: приманка в папке программы, установленной позже' {
    It 'I7: в папке появились чужие файлы — приманку снять' {
        $d = Join-Path $TestDrive 'FileZilla'
        New-Item -ItemType Directory $d -Force | Out-Null
        $bait = Join-Path $d 'sitemanager.xml'
        Set-Content $bait 'x'
        Test-BaitRetired $d @($bait) | Should -BeFalse
        Set-Content (Join-Path $d 'filezilla.xml') 'real'
        Test-BaitRetired $d @($bait) | Should -BeTrue
    }
    It 'I7: skip_if — сам файл приманки или папки нет — не снимать' {
        Test-BaitRetired (Join-Path $TestDrive 'nope') @() | Should -BeFalse
        $f = Join-Path $TestDrive 'id_backup'; Set-Content $f 'k'
        Test-BaitRetired $f @($f) | Should -BeFalse
    }
}

Describe 'Ревью: скрипт из командной строки вора' {
    It 'I8: системные и программные папки не трогаем' {
        $prot = @('C:\Windows', 'C:\Program Files', 'C:\Program Files (x86)', 'C:\ProgramData\Baitguard')
        Test-ScriptRemovable 'C:\Program Files\Baitguard\baitguard.ps1' $prot | Should -BeFalse
        Test-ScriptRemovable 'C:\Windows\System32\x.vbs' $prot | Should -BeFalse
        Test-ScriptRemovable 'C:\Users\u\AppData\Local\Temp\steal.ps1' $prot | Should -BeTrue
    }
    It 'I8: скрипт виден в сообщении' {
        $inc = @{ Id = 'pc-20261209-153012-1'; Name = 'python.exe'; Path = 'C:\py\python.exe'; Bait = 'b'; Parents = @(); Frozen = 1; Script = 'C:\t\steal.py' }
        Format-Alert $inc 'enforce' | Should -Match 'Скрипт: C:\\t\\steal.py'
    }
}
