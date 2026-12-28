"""Тексты интерфейса, склонения и вид иконки."""

from dataclasses import dataclass

from sit_tracker.controller import Status
from sit_tracker.settings import Mode

APP_NAME = "Учёт сидения"

MODE_NAMES = {
    Mode.SOFT: "Мягко",
    Mode.ESCALATING: "По нарастающей",
    Mode.HARD: "Жёстко",
}

GREEN = "#2e8b57"
YELLOW = "#f2b705"
RED = "#d93025"
GRAY = "#7a7f87"


@dataclass(frozen=True)
class IconSpec:
    """Вид иконки в трее."""

    text: str
    color: str
    """Цвет фона, #rrggbb."""
    badge: bool
    """Знак неисправности."""


def icon_spec(s: Status) -> IconSpec:
    """Вид иконки для состояния программы: цвет показывает, как близок порог."""
    raise NotImplementedError


def today_text(seconds: float, stood: int) -> str:
    """Итог за сегодня: сколько человек сидел и сколько раз вставал."""
    raise NotImplementedError


def reminder_text(minutes: int) -> str:
    """Предупреждение о сидении длиной minutes."""
    raise NotImplementedError


def snooze_text(minutes: float) -> str:
    """Подпись кнопки, которая откладывает предупреждение на minutes."""
    raise NotImplementedError
