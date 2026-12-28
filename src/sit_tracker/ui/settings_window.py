"""Окно настроек с проверкой камеры."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QDialog

from sit_tracker.camera import Camera, CheckResult
from sit_tracker.settings import Settings


class SettingsWindow(QDialog):
    """Окно настроек; значения, которые человек не менял, сохраняются без потери точности."""

    saved = Signal(Settings)
    test_camera = Signal(object)
    """Просьба проверить камеру с этим именем; None — первую рабочую. Ответ ждут в show_check."""

    def __init__(self, settings: Settings, cameras: list[Camera]) -> None:
        raise NotImplementedError

    def show_check(self, r: CheckResult) -> None:
        """Показывает ответ проверки камерой; кадр хранится, только пока окно открыто."""
        raise NotImplementedError
