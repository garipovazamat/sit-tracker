"""Программа целиком: контроллер, иконка, окна, уведомления, камера и файлы вместе."""

import html
import logging
import sqlite3
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from zoneinfo import ZoneInfo

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog

from sit_tracker.background_check import BackgroundCheck
from sit_tracker.camera import Camera, CheckResult
from sit_tracker.controller import Controller, Status
from sit_tracker.desktop import (
    Notifier,
    device_in_use,
    idle_seconds,
    list_cameras,
    mic_in_use,
)
from sit_tracker.export import export_csv
from sit_tracker.journal import Journal
from sit_tracker.presence import Check
from sit_tracker.settings import Mode, Settings, changed, load, save
from sit_tracker.system import Clock
from sit_tracker.ui.journal_window import JournalWindow
from sit_tracker.ui.reminder_window import ReminderWindow
from sit_tracker.ui.settings_window import SettingsWindow
from sit_tracker.ui.texts import describe_error, reminder_text
from sit_tracker.ui.tray import Tray
from sit_tracker.ui.wellbeing_window import WellbeingWindow

log = logging.getLogger(__name__)

_POLL_MS = 5000
"""Как часто контроллер ждёт вызова step."""


def is_in_call(
    cameras: Callable[[], list[Camera]] = list_cameras,
    device_in_use: Callable[[str], bool] = device_in_use,
    mic_in_use: Callable[[], bool] = mic_in_use,
) -> bool:
    """Занята ли любая камера компьютера или микрофон другой программой."""
    return any(device_in_use(camera.device) for camera in cameras()) or mic_in_use()


def create_folder_dialog() -> QFileDialog:
    """Окно выбора папки для выгрузки; выбранную папку сообщает его сигнал fileSelected."""
    dialog = QFileDialog(None, "Куда выгрузить журнал")
    dialog.setFileMode(QFileDialog.FileMode.Directory)
    dialog.setOption(QFileDialog.Option.ShowDirsOnly)
    return dialog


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
        super().__init__()
        self._settings_file = settings_file
        self._journal = journal
        self._camera = camera
        self._notifier = notifier
        self._tz = tz
        self._cameras = cameras
        self._create_folder_dialog = create_folder_dialog
        self._windows: dict[type[QDialog], QDialog] = {}
        """Последнее открытое окно каждого вида; оно могло уже закрыться."""
        self._finished = False

        self._controller = Controller(
            load(settings_file), journal, self, clock, idle, self._start_check, in_call, tz
        )
        self._settings_in_window = self._controller.settings
        """Настройки, с которыми открыто окно настроек."""
        self._timer = QTimer(self)
        self._timer.setInterval(_POLL_MS)
        self._timer.timeout.connect(self._controller.step)

        self.tray = self._create_tray()
        self._reminder = ReminderWindow()
        self._reminder.snoozed.connect(self._controller.snooze)
        # Кнопка есть только в уведомлении с вечерним вопросом.
        notifier.clicked.connect(self._open_wellbeing)

    def _create_tray(self) -> Tray:
        tray = Tray(self._tz)
        tray.mode_chosen.connect(self._change_mode)
        tray.pause_chosen.connect(self._controller.pause)
        tray.resume_chosen.connect(self._controller.resume)
        tray.wellbeing_clicked.connect(self._open_wellbeing)
        tray.settings_clicked.connect(self._open_settings)
        tray.journal_clicked.connect(self._open_journal)
        tray.export_clicked.connect(self._open_export)
        tray.quit_clicked.connect(self.quit)
        return tray

    def start(self) -> None:
        """Показывает иконку и начинает следить."""
        # Программа живёт в трее: её окна открываются и закрываются.
        QApplication.setQuitOnLastWindowClosed(False)
        self._controller.step()
        self.tray.show()
        self._timer.start()
        if self._camera is None:
            self._report_missing_models()

    def quit(self) -> None:
        """Выходит из программы."""
        # Раньше, чем Qt начнёт закрывать окна: закрытое ею окно предупреждения записалось бы
        # как отложенное.
        self.finish()
        QApplication.quit()

    def finish(self) -> None:
        """Перестаёт следить и заканчивает период; повторный вызов ничего не меняет."""
        if self._finished:
            return
        self._finished = True
        self._timer.stop()
        if self._camera is not None:
            self._camera.stop()
        self._controller.quit()

    def show_status(self, s: Status) -> None:
        """Обновляет иконку, меню и открытый журнал; без моделей всегда показывает неисправность."""
        self.tray.show_status(replace(s, fault=s.fault or self._camera is None))
        window = self._windows.get(JournalWindow)
        if isinstance(window, JournalWindow) and window.isVisible():
            window.refresh()

    def notify(self, minutes: int, sound: bool) -> None:
        """Показывает уведомление о сидении длиной minutes вместо прежнего."""
        self._notifier.send("reminder", reminder_text(minutes), "", sound=sound)

    def open_window(self, minutes: int, fullscreen: bool) -> None:
        """Открывает окно предупреждения о сидении длиной minutes."""
        self._reminder.open(minutes, fullscreen, self._controller.settings.repeat_min)

    def close_window(self) -> None:
        """Закрывает окно предупреждения."""
        self._reminder.close()

    def ask_wellbeing(self, sound: bool) -> None:
        """Предлагает уведомлением ответить на вечерний вопрос."""
        self._notifier.send(
            "evening",
            "Как вы себя чувствуете?",
            "Оцените спину, шею и голову",
            sound=sound,
            action="Ответить",
        )

    def _start_check(self, done: Callable[[CheckResult], None]) -> None:
        self._check_camera(self._controller.settings.camera, done)

    def _check_camera(
        self, name: str | None, done: Callable[[CheckResult], None], keep_frame: bool = False
    ) -> None:
        """Проверяет камеру name; без моделей сразу отвечает, что проверить нельзя."""
        if self._camera is None:
            done(CheckResult(Check.UNAVAILABLE, confidence=None, seconds=0))
        else:
            self._camera.start(name, done, keep_frame)

    def _report_missing_models(self) -> None:
        self._tell(
            "models",
            "Проверка камерой не работает",
            "Модели распознавания не найдены или испорчены. В папке программы выполните "
            "«uv run sit-tracker setup» и запустите программу заново.",
        )

    def _change_mode(self, mode: Mode) -> None:
        self._change_settings(replace(self._controller.settings, mode=mode))

    def _change_settings(self, new: Settings) -> None:
        self._controller.apply_settings(new)
        try:
            save(self._settings_file, new)
        except OSError as error:
            log.exception("Настройки не записались")
            self._tell(
                "settings",
                "Настройки не записались",
                f"Они действуют только до выхода из программы. {describe_error(error)}",
            )

    def _open_settings(self) -> None:
        self._open(SettingsWindow, self._create_settings_window)

    def _create_settings_window(self) -> SettingsWindow:
        self._settings_in_window = self._controller.settings
        window = SettingsWindow(self._settings_in_window, self._cameras())
        window.saved.connect(self._save_from_window)
        window.test_camera.connect(self._test_camera)
        return window

    def _save_from_window(self, new: Settings) -> None:
        """Меняет только то, что человек изменил в окне: режим за это время мог смениться в меню."""
        names = changed(self._settings_in_window, new)
        self._change_settings(
            replace(self._controller.settings, **{name: getattr(new, name) for name in names})
        )

    def _test_camera(self, name: str | None) -> None:
        window = self._windows[SettingsWindow]
        assert isinstance(window, SettingsWindow)
        if self._camera is None:
            self._report_missing_models()
        self._check_camera(name, window.show_check, keep_frame=True)

    def _open_wellbeing(self) -> None:
        self._open(WellbeingWindow, self._create_wellbeing_window)

    def _create_wellbeing_window(self) -> WellbeingWindow:
        window = WellbeingWindow()
        window.answered.connect(self._controller.save_wellbeing)
        return window

    def _open_journal(self) -> None:
        self._open(JournalWindow, self._create_journal_window)

    def _create_journal_window(self) -> JournalWindow:
        return JournalWindow(self._controller.read_day, self._controller.today, self._tz)

    def _open_export(self) -> None:
        self._open(QFileDialog, self._create_export_window)

    def _create_export_window(self) -> QFileDialog:
        window = self._create_folder_dialog()
        window.fileSelected.connect(self._export)
        return window

    def _export(self, folder: str) -> None:
        try:
            export_csv(self._journal, Path(folder), self._tz)
        except (OSError, sqlite3.Error) as error:
            log.exception("Выгрузка не удалась")
            self._tell("export", "Выгрузка не удалась", describe_error(error))
        else:
            self._tell("export", "Журнал выгружен", f"Файлы periods.csv и wellbeing.csv: {folder}")

    def _open(self, kind: type[QDialog], create: Callable[[], QDialog]) -> None:
        """Открывает окно вида kind, а уже открытое поднимает.

        Окно не блокирует остальные: иначе, пока оно открыто, не нажать кнопку в предупреждении.
        """
        window = self._windows.get(kind)
        if window is None or not window.isVisible():
            window = self._windows[kind] = create()
        window.showNormal()  # уже открытое могло быть свёрнуто
        window.raise_()
        window.activateWindow()

    def _tell(self, key: str, title: str, text: str) -> None:
        """Показывает уведомление с простым текстом, в котором могут быть любые знаки."""
        # GNOME читает текст уведомления как разметку.
        self._notifier.send(key, title, html.escape(text, quote=False))
