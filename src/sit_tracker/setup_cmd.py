"""Команда setup: готовит компьютер к запуску программы."""

from pathlib import Path

from sit_tracker.models import FACE, PERSON

MODELS = (FACE, PERSON)
"""Модели, без которых не работает проверка камерой."""


def models_dir() -> Path:
    """Папка моделей распознавания."""
    raise NotImplementedError


def prepare_computer() -> int:
    """Скачивает недостающие модели и создаёт ярлык в меню приложений; возвращает код выхода.

    Ход работы и ошибки печатает: команду запускают в терминале.
    """
    raise NotImplementedError
