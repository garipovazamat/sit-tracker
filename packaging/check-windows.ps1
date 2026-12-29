#Requires -Version 7.4
# Ставит собранную программу, проверяет, обновляет и удаляет. Пишет в настоящие папки программы,
# поэтому нужен компьютер, на котором ею не пользуются.
# Камеры на нём может не быть: её, окна и уведомления проверяет человек.
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
[Console]::OutputEncoding = [Text.Encoding]::UTF8  # иначе в журнале прогона вместо букв вопросы
Set-Location "$PSScriptRoot/.."

$app = "$env:LOCALAPPDATA\Programs\sit-tracker"
$data = "$env:LOCALAPPDATA\sit-tracker"
$shortcut = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Учёт сидения.lnk"
$name = 'HKCU:\Software\Classes\AppUserModelId\sit-tracker'
$settings = '{"evening_enabled": false}'

function Confirm-Fact($fact, $isTrue) {
    if (!$isTrue) { throw "Не так: $fact" }
    $fact
}

function Invoke-Setup($program) {
    $quiet = '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/LOG=$env:TEMP\setup.log"
    $setup = Start-Process $program $quiet -Wait -PassThru
    Confirm-Fact "$(Split-Path -Leaf $program): код выхода $($setup.ExitCode)" (!$setup.ExitCode)
}

function Read-Periods {
    & "$app\python.exe" -I -c @'
import sqlite3, sys
db = sqlite3.connect(f'file:{sys.argv[1]}?mode=ro', uri=True)
print(*db.execute('SELECT kind, end_reason FROM periods'))
'@ "$data\journal.db"
}

try {
    New-Item -ItemType Directory $data -Force | Out-Null
    Set-Content "$data\settings.json" $settings
    $installer = (Get-Item dist\sit-tracker_*_windows_x64.exe).FullName

    Invoke-Setup $installer
    & "$app\python.exe" -I packaging\check_detector.py tests\images
    'человек без лица найден, чашка нет'

    Start-Process $shortcut
    foreach ($attempt in 1..60) {
        Start-Sleep 0.5
        try { if (Read-Periods 2>$null) { break } }
        catch { }  # журнала ещё нет
    }
    Confirm-Fact 'программа из меню «Пуск» начала период' ((Read-Periods) -eq "('sitting', None)")
    $first = Get-Process sit-tracker

    Start-Process "$app\sit-tracker.exe" '-I', '-m', 'sit_tracker' -PassThru | Wait-Process -Timeout 60
    Confirm-Fact 'вторая копия закончила работу, первая работает' ("$((Get-Process sit-tracker).Id)" -eq $first.Id)
    Confirm-Fact 'период первой копии не тронут' ((Read-Periods) -eq "('sitting', None)")
    Confirm-Fact 'имя для уведомлений записано' (Test-Path $name)
    Confirm-Fact 'часовой пояс известен' (!(Select-String 'Часовой пояс' "$data\sit-tracker.log"))

    Invoke-Setup $installer
    Confirm-Fact 'перед обновлением программа закончила работу' $first.HasExited
    Confirm-Fact 'и записала в журнал выход' ((Read-Periods) -eq "('sitting', 'quit')")

    Invoke-Setup "$app\unins000.exe"
    Confirm-Fact 'программы, ярлыка и имени для уведомлений нет' `
        (!(Test-Path $app) -and !(Test-Path $shortcut) -and !(Test-Path $name))
    Confirm-Fact 'журнал и настройки на месте' `
        ((Test-Path "$data\journal.db") -and (Get-Content "$data\settings.json") -eq $settings)
}
catch {
    foreach ($log in "$env:TEMP\setup.log", "$data\sit-tracker.log") {
        "== $log"
        Get-Content $log -Tail 40 -ErrorAction Ignore
    }
    throw
}
