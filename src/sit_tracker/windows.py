"""То, что программа узнаёт у Windows и просит у неё; в Linux это делают camera, media и другие."""

import sys
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from cv2.typing import MatLike
from PySide6.QtCore import QObject, Signal

from sit_tracker.camera import Camera, CameraChecker

# Вызовов Windows mypy в других системах не знает и модуль там не проверяет.
assert sys.platform == "win32" or not TYPE_CHECKING

AUMID = "sit-tracker"
"""Имя, под которым Windows знает программу, когда та показывает уведомления."""
CAMERA_USERS = (
    r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\webcam"
)
"""Раздел реестра пользователя, где Windows отмечает, какие программы и когда брали камеру."""


def idle_seconds() -> float | None:
    """Сколько секунд не было мыши и клавиатуры; None — узнать не удалось."""
    raise NotImplementedError


def list_cameras() -> list[Camera]:
    """Камеры компьютера; device — номер камеры в DirectShow."""
    raise NotImplementedError


def device_in_use(device: str) -> bool:
    """Занята ли какая-нибудь камера другой программой: какая именно, Windows не сообщает.

    Если узнать не удалось, False.
    """
    raise NotImplementedError


def mic_in_use() -> bool:
    """Записывает ли сейчас какая-нибудь программа звук с микрофона.

    Если узнать не удалось, False.
    """
    raise NotImplementedError


def create_camera_checker(
    find: Callable[[MatLike], tuple[bool, float]], clock: Callable[[], float] = time.monotonic
) -> CameraChecker:
    """Проверка камерой через DirectShow."""
    raise NotImplementedError


class Notifier(QObject):
    """Показывает уведомления Windows; их сбой попадает только в лог."""

    clicked = Signal(str)
    """Нажато уведомление с действием; значение — его key."""

    def send(
        self,
        key: str,
        title: str,
        body: str,
        sound: bool = False,
        action: str | None = None,
    ) -> None:
        """Показывает уведомление вместо прежнего с тем же key.

        body — разметка, как и в GNOME; action — подпись кнопки.
        """
        raise NotImplementedError
