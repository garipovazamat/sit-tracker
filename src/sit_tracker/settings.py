"""Настройки программы и их файл."""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class Mode(StrEnum):
    """Режим предупреждений."""

    SOFT = "soft"
    ESCALATING = "escalating"
    HARD = "hard"


@dataclass(frozen=True)
class Settings:
    """Настройки программы; длительности в минутах."""

    limit_min: float = 30
    """Предупреждать после стольких минут непрерывного сидения."""
    repeat_min: float = 5
    """Повторять предупреждение через столько минут."""
    camera_after_min: float = 2
    """Проверять камерой после стольких минут без ввода."""
    camera_every_min: float = 1
    """Повторять проверку камерой через столько минут."""
    confirm_min: float = 1
    """Подтверждать уход в течение стольких минут."""
    no_input_limit_min: float = 120
    """Считать ушедшим после стольких минут без ввода."""
    mode: Mode = Mode.SOFT
    camera: str | None = None
    """Имя камеры; None — первая рабочая."""
    evening_enabled: bool = True
    """Задавать ли вечерний вопрос о самочувствии."""
    evening_time: str = "18:30"
    """Время вечернего вопроса, ЧЧ:ММ."""


RANGES: dict[str, tuple[float, float]] = {
    "limit_min": (1, 240),
    "repeat_min": (1, 60),
    "camera_after_min": (0.5, 30),
    "camera_every_min": (0.5, 30),
    "confirm_min": (0.5, 10),
    "no_input_limit_min": (10, 600),
}
"""Допустимые значения числовых настроек, включая границы."""


def load(path: Path) -> Settings:
    """Читает настройки; неверное или отсутствующее поле получает значение по умолчанию.

    Нечитаемый файл сохраняется рядом с суффиксом «.bak», и возвращаются настройки по умолчанию.
    """
    raise NotImplementedError


def save(path: Path, s: Settings) -> None:
    """Записывает настройки целиком: файл либо прежний, либо новый."""
    raise NotImplementedError


def changed(old: Settings | None, new: Settings) -> dict[str, str]:
    """Поля new, отличающиеся от old, со значениями в виде текста; без old — все поля."""
    raise NotImplementedError


def data_dir() -> Path:
    """Папка журнала и моделей с учётом XDG_DATA_HOME; создаётся, если её нет."""
    raise NotImplementedError


def config_dir() -> Path:
    """Папка настроек с учётом XDG_CONFIG_HOME; создаётся, если её нет."""
    raise NotImplementedError
