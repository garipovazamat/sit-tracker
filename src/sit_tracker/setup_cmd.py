"""Команда setup: готовит компьютер к запуску программы."""

import ctypes
import re
import sys
from pathlib import Path

from PySide6.QtCore import QStandardPaths

from sit_tracker.models import FACE, PERSON, ModelError, fetch, verified
from sit_tracker.settings import data_dir
from sit_tracker.ui.texts import APP_NAME, describe_error

MODELS = (FACE, PERSON)
"""Модели, без которых не работает проверка камерой."""

_SHORTCUTS = QStandardPaths.StandardLocation.ApplicationsLocation
"""Папка, из которой GNOME берёт программы пользователя для меню приложений."""
SHORTCUT = """\
[Desktop Entry]
Type=Application
Name={name}
Comment=Напоминает вставать из-за компьютера и ведёт журнал сидения
Exec={command}
Icon=preferences-system-time
Terminal=false
StartupNotify=false
Categories=Utility;
"""
"""Ярлык для меню приложений; command — параметр Exec."""


def models_dir() -> Path:
    """Папка моделей распознавания: в самой программе, если они поставлены вместе с ней."""
    installed = Path(sys.prefix) / "models"
    return installed if installed.is_dir() else data_dir() / "models"


def prepare_computer() -> int:
    """Скачивает недостающие модели и создаёт ярлык в меню приложений; возвращает код выхода.

    В Windows ярлык делает установщик. Ход работы и ошибки печатает: команду запускают в терминале.
    """
    try:
        if sys.platform != "win32":
            ctypes.CDLL("libxcb-cursor.so.0")
    except OSError:
        print("Нет библиотеки libxcb-cursor, без неё программа не откроет окна.")
        print("Установите её и повторите команду: sudo apt install libxcb-cursor0")
        return 1
    try:
        _download_missing_models(models_dir())
        if sys.platform == "win32":
            print("Готово: модели распознавания скачаны.")
            return 0
        shortcut = _create_shortcut()
    except (ModelError, OSError) as error:
        print(f"Не получилось: {describe_error(error)}")
        print("Повторите команду: модели, которые уже скачаны целиком, заново не скачиваются.")
        return 1
    print(f"Готово: в меню приложений появилась программа «{APP_NAME}» ({shortcut}).")
    return 0


def _download_missing_models(folder: Path) -> None:
    for model in MODELS:
        if verified(model, folder) is None:
            print(f"Скачиваю модель {model.file}, это может занять несколько минут…")
            fetch(model, folder)


def _create_shortcut() -> Path:
    """Создаёт ярлык, который запускает программу из текущего окружения Python."""
    command = Path(sys.executable).with_name("sit-tracker")
    folder = Path(QStandardPaths.writableLocation(_SHORTCUTS))
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "sit-tracker.desktop"
    path.write_text(SHORTCUT.format(name=APP_NAME, command=_quote(str(command))), encoding="utf-8")
    return path


def _quote(argument: str) -> str:
    """Параметр строки Exec по Desktop Entry Specification."""
    quoted = re.sub(r'(["`$\\])', r"\\\1", argument)
    # Любое значение в ярлыке читается ещё раз: обратная косая черта в нём удваивается.
    return '"' + quoted.replace("\\", "\\\\") + '"'
