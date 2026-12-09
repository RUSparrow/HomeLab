# Windows-часть здесь не запустить — проверяем, что скрипты разбираются и устроены как задумано.
BeforeAll { $root = Join-Path $PSScriptRoot '..' }

Describe 'Скрипты для ПК' {
    It '<_> разбирается без ошибок' -ForEach @('baitguard.ps1', 'bg-core.ps1') {
        $errs = $null
        [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $root $_), [ref]$null, [ref]$errs) | Out-Null
        $errs | Should -BeNullOrEmpty
    }
    It 'baitguard.ps1 подключает ядро из своей папки' {
        Get-Content (Join-Path $root 'baitguard.ps1') -Raw | Should -Match '\. \(Join-Path \$PSScriptRoot ''bg-core\.ps1''\)'
    }
    It 'аудит включается по GUID (не зависит от языка Windows)' {
        Get-Content (Join-Path $root 'baitguard.ps1') -Raw | Should -Match '0CCE921D-69AE-11D9-BED3-505054503030'
    }
    It 'служба пропускает события от самой себя' {
        Get-Content (Join-Path $root 'baitguard.ps1') -Raw | Should -Match '-eq \$PID'
    }
}

Describe 'Кодировка' {
    It '<_> сохранён в UTF-8 с BOM (иначе PowerShell 5.1 прочитает кириллицу как ANSI)' -ForEach @('baitguard.ps1', 'bg-core.ps1') {
        $b = [IO.File]::ReadAllBytes((Join-Path $root $_))
        ($b[0] -eq 0xEF -and $b[1] -eq 0xBB -and $b[2] -eq 0xBF) | Should -BeTrue
    }
}
