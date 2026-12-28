"""Программа целиком: контроллер, иконка, окна, уведомления, камера и файлы вместе."""

from collections.abc import Callable
from pathlib import Path
from zoneinfo import ZoneInfo

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QFileDialog

from sit_tracker.background_check import BackgroundCheck
from sit_tracker.camera import Camera, list_cameras
from sit_tracker.controller import Status
from sit_tracker.journal import Journal
from sit_tracker.media import device_in_use, mic_in_use
from sit_tracker.system import Clock, idle_seconds
from sit_tracker.ui.notify import Notifier
from sit_tracker.ui.tray import Tray


def is_in_call(
    cameras: Callable[[], list[Camera]] = list_cameras,
    device_in_use: Callable[[str], bool] = device_in_use,
    mic_in_use: Callable[[], bool] = mic_in_use,
) -> bool:
    """Занята ли любая камера компьютера или микрофон другой программой."""
    raise NotImplementedError


def create_folder_dialog() -> QFileDialog:
    """Окно выбора папки для выгрузки; выбранную папку сообщает его сигнал fileSelected."""
    raise NotImplementedError


class App(QObject):
    """Соединяет контроллер с меню, окнами, уведомлениями, камерой и файлом настроек.

    Для контроллера это его View.
    """

    tray: Tray

    def __init__(
        self,
        settings_file: Path,
        journal: Journal,
        camera: BackgroundCheck | None,
        notifier: Notifier,
        clock: Clock,
        tz: ZoneInfo,
        idle: Callable[[], float | None] = idle_seconds,
        in_call: Callable[[], bool] = is_in_call,
        cameras: Callable[[], list[Camera]] = list_cameras,
        create_folder_dialog: Callable[[], QFileDialog] = create_folder_dialog,
    ) -> None:
        """Начинает период сидения; на экране ничего нет до start.

        camera — None, если нет моделей распознавания: проверять тогда нечем.
        """
        raise NotImplementedError

    def start(self) -> None:
        """Показывает иконку и начинает следить."""
        raise NotImplementedError

    def quit(self) -> None:
        """Заканчивает период и цикл событий; повторный вызов ничего не меняет."""
        raise NotImplementedError

    def show_status(self, s: Status) -> None:
        """Обновляет иконку и меню; без моделей всегда показывает неисправность."""
        raise NotImplementedError

    def notify(self, minutes: int, sound: bool) -> None:
        """Показывает уведомление о сидении длиной minutes вместо прежнего."""
        raise NotImplementedError

    def open_window(self, minutes: int, fullscreen: bool) -> None:
        """Открывает окно предупреждения о сидении длиной minutes."""
        raise NotImplementedError

    def close_window(self) -> None:
        """Закрывает окно предупреждения."""
        raise NotImplementedError

    def ask_wellbeing(self) -> None:
        """Предлагает уведомлением ответить на вечерний вопрос."""
        raise NotImplementedError
