"""Команды sit-tracker и sit-tracker setup."""

import sys
from pathlib import Path
from zoneinfo import ZoneInfo

from PySide6.QtWidgets import QApplication


def main(argv: list[str] | None = None) -> int:
    """Выполняет команду и возвращает код выхода; argv — параметры без имени программы."""
    raise NotImplementedError


def launch(application: QApplication) -> int:
    """Работает, пока человек не выйдет из программы, и возвращает код выхода.

    Вторая копия только сообщает, что программа уже запущена. Если запуститься нельзя,
    показывает причину и возвращает 1.
    """
    raise NotImplementedError


def start_log(file: Path) -> None:
    """Пишет в file ход работы и необработанные ошибки, в том числе из обработчиков Qt."""
    raise NotImplementedError


def find_time_zone() -> ZoneInfo:
    """Часовой пояс системы; UTC, если его имя неизвестно."""
    raise NotImplementedError


if __name__ == "__main__":
    sys.exit(main())
