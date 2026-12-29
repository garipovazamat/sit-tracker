"""Часы программы и время без ввода."""

import logging
import sys
import time
from collections.abc import Callable

from PySide6.QtDBus import QDBusConnection, QDBusMessage

log = logging.getLogger(__name__)

_IDLE_TIMEOUT_MS = 500
"""Сколько ждать ответа GNOME: на это время замирает интерфейс."""


def _boot_time() -> float:
    if sys.platform == "win32":  # там и эти часы идут, пока компьютер спит
        return time.monotonic()
    return time.clock_gettime(time.CLOCK_BOOTTIME)


class Clock:
    """Часы программы: системное время запуска плюс время, прошедшее с него.

    Прошедшее время включает сон компьютера и не зависит от перевода системных часов.
    """

    def __init__(
        self, wall: Callable[[], float] = time.time, boot: Callable[[], float] = _boot_time
    ) -> None:
        self._boot = boot
        self._wall_at_boot = wall() - boot()

    def now(self) -> float:
        """Текущий момент в секундах Unix."""
        return self._wall_at_boot + self._boot()


def idle_seconds() -> float | None:
    """Сколько секунд не было мыши и клавиатуры, по данным GNOME; None — узнать не удалось."""
    request = QDBusMessage.createMethodCall(
        "org.gnome.Mutter.IdleMonitor",
        "/org/gnome/Mutter/IdleMonitor/Core",
        "org.gnome.Mutter.IdleMonitor",
        "GetIdletime",
    )
    reply = QDBusConnection.sessionBus().call(request, timeout=_IDLE_TIMEOUT_MS)
    if reply.type() is not QDBusMessage.MessageType.ReplyMessage:
        log.debug("GNOME не сообщил время без ввода: %s", reply.errorMessage())
        return None
    (idle_ms,) = reply.arguments()
    return float(idle_ms) / 1000
