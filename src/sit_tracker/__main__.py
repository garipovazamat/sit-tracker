"""Команды sit-tracker и sit-tracker setup."""

import argparse
import logging
import os
import signal
import sqlite3
import sys
from collections.abc import Callable
from contextlib import closing
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import TracebackType
from typing import NoReturn
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from PySide6.QtCore import (
    QLibraryInfo,
    QLockFile,
    QProcess,
    QSocketNotifier,
    QStandardPaths,
    Qt,
    QTimeZone,
    QTranslator,
)
from PySide6.QtWidgets import QApplication, QMessageBox
from shiboken6 import delete

from sit_tracker.app import App
from sit_tracker.background_check import BackgroundCheck
from sit_tracker.desktop import CameraChecker, Notifier
from sit_tracker.detector import PersonDetector
from sit_tracker.journal import Journal, SchemaTooNewError
from sit_tracker.models import ModelError
from sit_tracker.settings import config_dir, data_dir
from sit_tracker.setup_cmd import models_dir, prepare_computer
from sit_tracker.system import Clock
from sit_tracker.ui.texts import APP_NAME, describe_error

log = logging.getLogger(__name__)

_LOG_BYTES = 1_000_000
"""Наибольший размер файла лога; кроме него хранится один прежний."""
_NOTIFICATION_WAIT_MS = 5000
"""Сколько вторая копия ждёт, пока покажется её уведомление."""


def main(argv: list[str] | None = None) -> int:
    """Выполняет команду и возвращает код выхода; argv — параметры без имени программы."""
    parser = argparse.ArgumentParser(
        prog="sit-tracker", description="Учёт сидения за компьютером. Без команды — запуск."
    )
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("setup", help="скачать модели распознавания и создать ярлык")
    if parser.parse_args(argv).command == "setup":
        return prepare_computer()
    return launch(QApplication(["sit-tracker"]))


def show_failure(reason: str) -> None:
    """Показывает окно с причиной, по которой программа не запустилась, и ждёт, пока закроют."""
    message = QMessageBox(QMessageBox.Icon.Critical, APP_NAME, reason)
    message.setTextFormat(Qt.TextFormat.PlainText)
    message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    message.exec()


def launch(application: QApplication, show_failure: Callable[[str], None] = show_failure) -> int:
    """Работает, пока человек не выйдет из программы, и возвращает код выхода.

    Вторая копия только сообщает, что программа уже запущена. Если запуститься нельзя,
    показывает причину и возвращает 1.
    """
    _translate_qt_windows(application)
    try:
        lock = _take_lock()
        if lock is None:
            _report_already_running()
            return 0
        return _run(application, lock)
    except Exception as error:
        log.exception("Программа не запустилась")
        show_failure(_explain_failure(error))
        return 1


def _run(application: QApplication, lock: QLockFile) -> int:
    """Работа единственной копии программы от открытия журнала до выхода."""
    start_log(data_dir() / "sit-tracker.log")
    log.info("Программа запущена")
    with closing(Journal(_journal_file())) as journal:
        camera = _create_camera_check()
        notifier = Notifier()
        app = App(
            config_dir() / "settings.json", journal, camera, notifier, Clock(), find_time_zone()
        )
        _quit_on_system_request(app)
        # Qt может закончить работу и сама, например при выходе из сеанса.
        application.aboutToQuit.connect(app.finish)
        app.start()
        code = application.exec()
        # Вместе с notifier завершается и notify-send, который ещё ждёт нажатия.
        delete(notifier)
    log.info("Программа закрыта")
    if camera is not None and camera.running:
        _exit_during_check(code, lock)
    return code


def _exit_during_check(code: int, lock: QLockFile) -> NoReturn:
    """Завершает процесс, не дожидаясь камеры; журнал к этому моменту закрыт."""
    # При обычном завершении Python обрывает остальные потоки, и если поток работает внутри
    # OpenCV, процесс падает. А os._exit ничего не закрывает сам.
    lock.unlock()
    logging.shutdown()
    os._exit(code)


def start_log(file: Path) -> None:
    """Пишет в file ход работы и необработанные ошибки главного потока, в том числе из слотов Qt."""
    handler = RotatingFileHandler(file, maxBytes=_LOG_BYTES, backupCount=1, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    # Из других потоков работает только проверка камерой, а она исключений не бросает.
    sys.excepthook = _log_unhandled


def _log_unhandled(
    kind: type[BaseException], error: BaseException, traceback: TracebackType | None
) -> None:
    log.critical("Необработанная ошибка", exc_info=(kind, error, traceback))


def find_time_zone() -> ZoneInfo:
    """Часовой пояс системы; UTC, если его имя неизвестно."""
    name = QTimeZone.systemTimeZoneId().toStdString()
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        log.warning("Часовой пояс системы неизвестен (%r), время считается по UTC", name)
        return ZoneInfo("UTC")


def _journal_file() -> Path:
    return data_dir() / "journal.db"


def _take_lock() -> QLockFile | None:
    """Замок, который держит работающая копия программы; None, если его держит другая копия.

    OSError, если замок не создать: без него две копии портили бы друг другу журнал.
    """
    folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.RuntimeLocation)
    if sys.platform == "win32":  # там RuntimeLocation — сама домашняя папка
        folder = str(data_dir())
    if not folder:
        raise OSError(
            "нет папки для служебных файлов, проверьте переменную окружения XDG_RUNTIME_DIR"
        )
    lock = QLockFile(str(Path(folder, "sit-tracker.lock")))
    # По умолчанию замок старше 30 секунд Qt считает брошенным.
    lock.setStaleLockTime(0)
    if lock.tryLock(0):
        return lock
    if lock.error() is QLockFile.LockError.LockFailedError:
        return None
    # Подробнее причину Qt не сообщает: без места на диске это UnknownError.
    raise OSError(
        f"не записывается файл {lock.fileName()}, проверьте место на диске и права на папку "
        f"({lock.error().name})"
    )


def _report_already_running() -> None:
    notifier = Notifier()
    notifier.send("already_running", APP_NAME, "Программа уже запущена")
    # Вместе с notifier завершился бы и notify-send, ничего не успев показать.
    for process in notifier.findChildren(QProcess):
        process.waitForFinished(_NOTIFICATION_WAIT_MS)


def _explain_failure(error: Exception) -> str:
    """Причина, по которой программа не запустилась, и что с ней делать."""
    match error:
        case SchemaTooNewError():
            return str(error)
        case sqlite3.OperationalError():
            return f"Журнал {_journal_file()} не открылся: {error}."
        case sqlite3.DatabaseError():
            return (
                f"Журнал {_journal_file()} испорчен: {error}. Программа его не изменила. "
                "Чтобы начать новый журнал, переименуйте этот файл."
            )
        case _:
            return f"Ошибка при запуске: {describe_error(error)}."


def _create_camera_check() -> BackgroundCheck | None:
    """Проверка камерой; None, если нет моделей распознавания."""
    try:
        detector = PersonDetector(models_dir())
    except ModelError as error:
        log.warning("Проверка камерой не работает: %s", error)
        return None
    return BackgroundCheck(CameraChecker(detector.find).check)


def _quit_on_system_request(app: App) -> None:
    """Заканчивает программу по SIGTERM и SIGINT, а в Windows — вместе с сеансом."""
    if sys.platform == "win32":
        # О конце сеанса Windows сообщает окнам, а у программы в трее их может не быть.
        # winId создаёт окно меню, но не показывает его; дальше выходом занимается Qt.
        app.tray.contextMenu().winId()
        return
    # Обработчики сигналов Python вызывает между своими командами, а их нет, пока работает
    # цикл событий Qt. Поэтому цикл будит байт, который при сигнале попадает в канал.
    received, wakeup = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
    signal.set_wakeup_fd(wakeup)
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: None)
    QSocketNotifier(received, QSocketNotifier.Type.Read, app).activated.connect(app.quit)


def _translate_qt_windows(application: QApplication) -> None:
    """Переводит на русский кнопки и меню, которые рисует сама Qt."""
    translator = QTranslator(application)
    folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if translator.load("qtbase_ru", folder):
        application.installTranslator(translator)


if __name__ == "__main__":
    sys.exit(main())
