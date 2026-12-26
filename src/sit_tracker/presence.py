"""Присутствие человека за компьютером: состояния и границы периодов."""

from dataclasses import dataclass
from enum import StrEnum

from sit_tracker.settings import Settings


class State(StrEnum):
    """Состояние человека."""

    SITTING = "sitting"
    AWAY = "away"
    PAUSED = "paused"


class Check(StrEnum):
    """Ответ проверки камерой."""

    PERSON = "person"
    """На кадре человек."""
    EMPTY = "empty"
    """На кадре никого."""
    BUSY = "busy"
    """Камеру держит другая программа."""
    UNAVAILABLE = "unavailable"
    """Камеры нет, она не отвечает или кадр слишком тёмный."""


@dataclass(frozen=True)
class Transition:
    """Смена состояния: конец прежнего периода и начало нового."""

    at: float
    """Секунды Unix, когда прежний период кончился и начался новый."""
    reason: str
    """Чем кончился прежний период: left, returned, returned_camera, sleep, no_input,
    camera_fault, pause, resume, quit."""
    to: State | None
    """Новое состояние; None — программа закрывается."""


class PresenceTracker:
    """Определяет по вводу и ответам камеры, сидит ли человек, и датирует смены состояния.

    Время приходит в аргументах: трекер не обращается к часам, камере и системе.
    """

    settings: Settings
    """Текущие настройки; их можно заменить на ходу."""
    window_open: bool
    """Открыто ли окно предупреждения."""
    state: State
    state_since: float
    """Начало текущего периода."""
    last_confirmed: float
    """Последнее подтверждение присутствия: ввод, человек на кадре или занятая камера."""
    fault: bool
    """Последняя проверка камерой не удалась."""
    paused_until: float | None
    """Конец паузы; None — до ручного продолжения."""

    def __init__(self, settings: Settings, now: float) -> None:
        """Начинает с периода сидения в момент now."""
        raise NotImplementedError

    @property
    def confirming(self) -> bool:
        """Идёт ли подтверждение ухода."""
        raise NotImplementedError

    def tick(self, now: float, idle: float | None) -> list[Transition]:
        """Учитывает очередной опрос: idle — секунды без ввода, None — неизвестно."""
        raise NotImplementedError

    def wants_camera(self, now: float) -> bool:
        """Пора ли проверить камерой."""
        raise NotImplementedError

    def camera_result(self, now: float, check: Check, requested_at: float) -> list[Transition]:
        """Учитывает ответ проверки камерой, начатой в requested_at."""
        raise NotImplementedError

    def pause(self, now: float, until: float | None) -> list[Transition]:
        """Начинает паузу до until; None — до ручного продолжения."""
        raise NotImplementedError

    def resume(self, now: float) -> list[Transition]:
        """Заканчивает паузу по команде человека."""
        raise NotImplementedError

    def stop(self, now: float) -> list[Transition]:
        """Закрывает текущий период при выходе из программы."""
        raise NotImplementedError

    def sitting_seconds(self, now: float) -> float:
        """Сколько секунд длится текущее сидение; 0, если человек не сидит."""
        raise NotImplementedError
