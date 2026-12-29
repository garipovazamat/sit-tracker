"""То, что программа узнаёт у Windows и просит у неё; в Linux это делают camera, media и другие."""

import sys
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QSystemTrayIcon, QWidget

from sit_tracker.camera import Camera, Capture

# Вызовов Windows mypy в других системах не знает и модуль там не проверяет.
assert sys.platform == "win32" or not TYPE_CHECKING

CONSENT_STORE = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore"
"""Раздел реестра пользователя, где Windows отмечает, кто и когда брал камеру и микрофон."""


def idle_seconds() -> float | None:
    """Сколько секунд не было мыши и клавиатуры; None — узнать не удалось."""
    raise NotImplementedError


def list_cameras() -> list[Camera]:
    """Камеры компьютера; device — номер камеры в DirectShow."""
    raise NotImplementedError


def open_camera(device: str) -> Capture:
    """Включает камеру с номером device; если она не открылась, её кадры не читаются."""
    raise NotImplementedError


def device_in_use(device: str) -> bool:
    """Занята ли какая-нибудь камера другой программой: какая именно, Windows не сообщает."""
    raise NotImplementedError


def mic_in_use() -> bool:
    """Записывает ли сейчас другая программа звук с микрофона; если узнать не удалось, False."""
    raise NotImplementedError


class Notifier(QObject):
    """Показывает уведомления от имени иконки в трее."""

    clicked = Signal(str)
    """Нажато уведомление с действием; значение — его key."""

    def show_through(self, icon: QSystemTrayIcon) -> None:
        """Задаёт иконку, от имени которой показываются уведомления."""
        raise NotImplementedError

    def send(
        self,
        key: str,
        title: str,
        body: str,
        sound: bool = False,
        action: str | None = None,
    ) -> None:
        """Показывает уведомление вместо прежнего; body — разметка, как и в GNOME.

        С action нажатие на уведомление сообщает сигнал clicked.
        """
        raise NotImplementedError


def create_session_window() -> QWidget:
    """Невидимое окно, без которого Qt не узнаёт о выходе из сеанса и выключении компьютера."""
    raise NotImplementedError
