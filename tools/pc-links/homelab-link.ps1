# Обработчик ссылок homelab: с сайта «Файлы» (кнопки «FileZilla» и «Syncthing»). Ставится install.ps1.
#   homelab:filezilla/<логин>:<пароль>@<сервер>:<порт>  — открыть FileZilla с готовым входом
#   homelab:syncthing/off | homelab:syncthing/on        — пауза / продолжение папки HomeLab на этом ПК
# Ссылку может открыть любой сайт, поэтому принимаем только эти формы и только наш сервер.
param([string]$Link)
$ErrorActionPreference = 'Stop'
$Folder = 'homelab'
$Api = 'https://127.0.0.1:8384'

function Show-Message([string]$text, [int]$icon = 64) {
    [void](New-Object -ComObject WScript.Shell).Popup($text, 6, 'HomeLab', $icon)
}

function Invoke-Syncthing([string]$method, [string]$path, [string]$body) {
    [xml]$cfg = Get-Content -LiteralPath "$env:LOCALAPPDATA\Syncthing\config.xml" -Raw -Encoding UTF8
    $req = [Net.HttpWebRequest]::Create("$Api$path")
    $req.Method = $method
    $req.Timeout = 8000
    $req.Proxy = $null
    $req.Headers['X-API-Key'] = $cfg.configuration.gui.apikey
    # Сертификат у Syncthing самоподписанный; адрес — всегда этот же компьютер
    $req.ServerCertificateValidationCallback = { $true }
    if ($body) {
        $bytes = [Text.Encoding]::UTF8.GetBytes($body)
        $req.ContentType = 'application/json'
        $s = $req.GetRequestStream(); $s.Write($bytes, 0, $bytes.Length); $s.Close()
    }
    $res = $req.GetResponse()
    try { (New-Object IO.StreamReader($res.GetResponseStream())).ReadToEnd() } finally { $res.Close() }
}

try {
    if ($Link -cmatch '^homelab:filezilla/([A-Za-z0-9_-]{1,64}):([A-Za-z0-9_-]{1,64})@(spalab\.duckdns\.org|192\.168\.0\.176):([0-9]{1,5})/?\z') {
        $url = "ftp://$($Matches[1]):$($Matches[2])@$($Matches[3]):$($Matches[4])/"
        $exe = "$env:ProgramFiles\FileZilla FTP Client\filezilla.exe"
        if (-not (Test-Path -LiteralPath $exe)) { throw 'FileZilla не найден. Установите его с filezilla-project.org.' }
        Start-Process -FilePath $exe -ArgumentList $url
    }
    elseif ($Link -cmatch '^homelab:syncthing/(on|off)/?\z') {
        $pause = $Matches[1] -eq 'off'
        try {
            [void](Invoke-Syncthing 'PATCH' "/rest/config/folders/$Folder" (@{ paused = $pause } | ConvertTo-Json -Compress))
            $now = (Invoke-Syncthing 'GET' "/rest/config/folders/$Folder" | ConvertFrom-Json).paused
        }
        catch { throw "Syncthing не отвечает. Запущен ли SyncTrayzor?`n`n$($_.Exception.Message)" }
        if ($now -ne $pause) { throw 'Syncthing не изменил состояние папки.' }
        if ($pause) { Show-Message 'Syncthing на паузе: папка HomeLab на этом ПК не синхронизируется.' }
        else { Show-Message 'Syncthing включён: папка HomeLab снова синхронизируется.' }
    }
    else { throw 'Неизвестная ссылка homelab:' }
}
catch { Show-Message $_.Exception.Message 48; exit 1 }
