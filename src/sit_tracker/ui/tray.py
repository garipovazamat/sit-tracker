"""Иконка в трее и её меню."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QSystemTrayIcon

from sit_tracker.controller import Status
from sit_tracker.settings import Mode


class Tray(QSystemTrayIcon):
    """Иконка в трее с меню; до первого show_status у неё нет картинки."""

    mode_chosen = Signal(Mode)
    pause_chosen = Signal(object)
    """Длина паузы в минутах; None — до включения."""
    resume_chosen = Signal()
    settings_clicked = Signal()
    export_clicked = Signal()
    quit_clicked = Signal()

    def __init__(self) -> None:
        raise NotImplementedError

    def show_status(self, s: Status) -> None:
        """Обновляет иконку и меню."""
        raise NotImplementedError
