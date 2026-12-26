"""Когда и чем предупреждать о долгом сидении; когда задать вечерний вопрос."""

from datetime import date, datetime
from enum import StrEnum

from sit_tracker.settings import Settings


class Level(StrEnum):
    """Чем предупредить."""

    NOTIFY = "notify"
    """Тихое уведомление."""
    SOUND = "sound"
    """Уведомление со звуком."""
    WINDOW = "window"
    """Окно поверх всех окон."""
    FULLSCREEN = "fullscreen"
    """Окно на весь экран на каждом мониторе."""


class ReminderPolicy:
    """Расписание предупреждений в пределах одного периода сидения."""

    def __init__(self, settings: Settings) -> None:
        raise NotImplementedError

    def due(self, sat: float) -> Level | None:
        """Уровень предупреждения, если при sat секундах сидения оно наступило, иначе None.

        Наступившее предупреждение считается выданным.
        """
        raise NotImplementedError

    def snooze(self, sat: float) -> None:
        """Откладывает следующее предупреждение на repeat_min от sat."""
        raise NotImplementedError

    def update(self, settings: Settings, sat: float) -> None:
        """Применяет новые настройки, когда человек сидит sat секунд."""
        raise NotImplementedError

    def reset(self) -> None:
        """Начинает расписание заново для нового периода сидения."""
        raise NotImplementedError


def evening_due(
    settings: Settings, now_local: datetime, sitting: bool, last_asked: date | None
) -> bool:
    """Пора ли задать вечерний вопрос о самочувствии."""
    raise NotImplementedError
