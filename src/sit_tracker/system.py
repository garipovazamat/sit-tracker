"""Часы программы и время без ввода."""

import time
from collections.abc import Callable


def _boot_time() -> float:
    return time.clock_gettime(time.CLOCK_BOOTTIME)


class Clock:
    """Часы программы: системное время запуска плюс время, прошедшее с него.

    Прошедшее время включает сон компьютера и не зависит от перевода системных часов.
    """

    def __init__(
        self, wall: Callable[[], float] = time.time, boot: Callable[[], float] = _boot_time
    ) -> None:
        raise NotImplementedError

    def now(self) -> float:
        """Текущий момент в секундах Unix."""
        raise NotImplementedError


def idle_seconds() -> float | None:
    """Сколько секунд не было мыши и клавиатуры, по данным GNOME; None — узнать не удалось."""
    raise NotImplementedError
