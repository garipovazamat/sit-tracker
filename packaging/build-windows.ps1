#Requires -Version 7.4
# Собирает dist/sit-tracker_<версия>_windows_x64.exe. Внутри всё своё: Python, библиотеки и модели.
# Нужны uv, Inno Setup 6 и интернет.
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
[Console]::OutputEncoding = [Text.Encoding]::UTF8  # иначе в журнале прогона вместо букв вопросы
Set-Location "$PSScriptRoot/.."

$version = uv version --short
$build = Join-Path ([IO.Path]::GetTempPath()) "sit-tracker-build-$PID"
$app = "$build/sit-tracker"
$site = "$app/Lib/site-packages"
$platform = '--python-platform', 'x86_64-pc-windows-msvc', '--python-version', '3.12'
try {
    'Python и библиотеки'
    uv python install --quiet --no-bin --no-registry --install-dir "$build/python" cpython-3.12-windows-x86_64-none
    Move-Item "$build/python/cpython-3.12.*" $app
    uv export --quiet --frozen --no-dev --no-emit-project --output-file "$build/requirements.txt"
    uv build --quiet --wheel --out-dir "$build/wheel"
    Remove-Item -Recurse -Force "$site/*"
    uv pip install --quiet @platform --target $site --requirements "$build/requirements.txt"
    uv pip install --quiet @platform --target $site --no-deps (Get-Item "$build/wheel/*.whl")

    'Лишнее'
    Remove-Item -Recurse -Force "$site/bin"
    Get-ChildItem $app | Where-Object Name -In BUILD, include, libs, python, Scripts, tcl |
        Remove-Item -Recurse -Force
    Get-ChildItem "$app/Lib" |
        Where-Object Name -In ensurepip, idlelib, lib2to3, pydoc_data, tkinter, turtledemo |
        Remove-Item -Recurse -Force
    Remove-Item "$app/DLLs/*" -Include '_test*', '_ctypes_test*', '_tkinter*', 'tcl*', 'tk*'
    # Программе нужны четыре модуля Qt из нескольких десятков, а из дополнений — экран и стиль.
    $qt = "$site/PySide6"
    $needed = '_*', 'support', 'plugins', 'translations', 'pyside6.abi3.dll', 'msvcp*', 'vcruntime*'
    $needed += 'Core', 'DBus', 'Gui', 'Widgets' | ForEach-Object { "Qt6$_.dll", "Qt$_.pyd" }
    Get-ChildItem $qt -Exclude $needed | Remove-Item -Recurse -Force
    Get-ChildItem "$qt/plugins" -Exclude platforms, styles | Remove-Item -Recurse -Force
    Remove-Item "$qt/plugins/platforms/*" -Exclude qwindows.dll
    Remove-Item "$qt/translations/*" -Exclude qtbase_ru.qm
    # FFmpeg читает видеофайлы, а камеру OpenCV открывает без неё.
    Remove-Item "$site/cv2/opencv_videoio_ffmpeg*.dll"

    'Модели'
    @'
import sys
from pathlib import Path

from sit_tracker.models import fetch
from sit_tracker.setup_cmd import MODELS

for model in MODELS:
    fetch(model, Path(sys.argv[1]))
'@ | uv run --quiet python - "$app/models"

    'Запуск и лицензии'
    # pythonw не открывает консоль, а под своим именем программу видно в диспетчере задач.
    Move-Item "$app/pythonw.exe" "$app/sit-tracker.exe"
    Get-Content packaging/copyright-windows, LICENSE | Set-Content "$app/Лицензии.txt"
    # Иначе Python скомпилировал бы модули при запуске, и эти файлы остались бы после удаления.
    # Сверять их со временем изменения модулей нельзя: установщик его округляет.
    uv run --quiet python -m compileall -q -f -j 0 --invalidation-mode unchecked-hash -s $app "$app/Lib"

    'Установщик'
    & "${env:ProgramFiles(x86)}/Inno Setup 6/ISCC.exe" /Q "/DVersion=$version" "/DApp=$app" packaging/windows.iss
}
finally {
    Remove-Item -Recurse -Force $build
}
