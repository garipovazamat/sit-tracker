"""Запуск программы внутри процесса тестов: отказ запуска, лог и часовой пояс.

Работу настоящего процесса проверяет tests/test_main.py.
"""

import logging
import os
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from common import linux_only
from sit_tracker.__main__ import find_time_zone, launch, start_log
from sit_tracker.journal import Journal
from sit_tracker.settings import data_dir


@pytest.fixture(autouse=True)
def restored_process_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Возвращает на место то, что запуск меняет на весь процесс."""
    root = logging.getLogger()
    handlers, level = root.handlers.copy(), root.level
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    yield
    for handler in set(root.handlers) - set(handlers):
        root.removeHandler(handler)
        handler.close()
    root.setLevel(level)


def fail_to_launch(application: QApplication) -> tuple[int, str]:
    """Код выхода и сообщение о том, почему программа не запустилась."""
    shown: list[str] = []
    # Если программа всё-таки запустится, через 5 секунд она закончит работу с кодом 0.
    too_late = QTimer(singleShot=True, interval=5000)
    too_late.timeout.connect(application.quit)
    too_late.start()
    code = launch(application, show_failure=shown.append)
    too_late.stop()
    return code, "\n".join(shown)


@contextmanager
def full_disk() -> Iterator[None]:
    """Диск, на котором нет места: создать файл можно, а записать в него нельзя ни байта."""
    import resource  # в Windows его нет

    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, hard))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))


def test_damaged_journal_is_reported_and_left_as_is(qapp: QApplication) -> None:
    # arrange
    db = data_dir() / "journal.db"
    db.write_bytes(b"not a database, but the only copy of it" * 100)

    # act
    code, message = fail_to_launch(qapp)

    # assert
    assert code == 1
    assert f"Журнал {db} испорчен" in message
    assert "sqlite3.DatabaseError" in (data_dir() / "sit-tracker.log").read_text(encoding="utf-8")
    assert db.read_bytes() == b"not a database, but the only copy of it" * 100


def test_journal_of_newer_program_is_reported_and_left_as_is(qapp: QApplication) -> None:
    # arrange: версии 99 программа ещё не знает
    db = data_dir() / "journal.db"
    with closing(sqlite3.connect(db)) as newer:
        newer.execute("PRAGMA user_version = 99")
    before = db.read_bytes()

    # act
    code, message = fail_to_launch(qapp)

    # assert
    assert code == 1
    assert "Обновите программу" in message
    assert db.read_bytes() == before


def test_journal_busy_in_other_program_is_not_called_damaged(qapp: QApplication) -> None:
    # arrange: после сбоя период остался открытым, и при запуске его нужно закрыть
    db = data_dir() / "journal.db"
    with closing(Journal(db)) as crashed:
        crashed.start(1000, limit_s=1800)

    # act
    with closing(sqlite3.connect(db, isolation_level=None)) as other_program:
        other_program.execute("BEGIN IMMEDIATE")
        code, message = fail_to_launch(qapp)

    # assert
    assert code == 1
    assert f"Журнал {db} не открылся" in message
    assert "испорчен" not in message


@linux_only(reason="RLIMIT_FSIZE есть только в Linux")
def test_program_does_not_start_when_lock_file_cannot_be_written(qapp: QApplication) -> None:
    # act
    with full_disk():
        code, message = fail_to_launch(qapp)

    # assert: это отказ, а не ответ «Программа уже запущена», и журнал программа не тронула
    assert code == 1
    assert f"{os.environ['XDG_RUNTIME_DIR']}/sit-tracker.lock" in message
    assert "место на диске" in message
    assert not (data_dir() / "journal.db").exists()


@linux_only(reason="XDG_RUNTIME_DIR есть только в Linux")
def test_program_does_not_start_when_there_is_no_folder_for_lock_file(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # arrange: вместо папки для файла замка — файл, и запасную папку Qt создать тоже негде
    not_folder = tmp_path / "file"
    not_folder.touch()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(not_folder))
    monkeypatch.setenv("TMPDIR", str(not_folder))

    # act
    code, message = fail_to_launch(qapp)

    # assert
    assert code == 1
    assert "XDG_RUNTIME_DIR" in message
    assert not (data_dir() / "journal.db").exists()


def test_error_in_qt_handler_is_logged_and_next_events_are_handled(
    qapp: QApplication, tmp_path: Path
) -> None:
    # arrange
    start_log(tmp_path / "sit-tracker.log")
    handled: list[str] = []

    def fail() -> None:
        raise RuntimeError("ошибка в обработчике")

    # act
    QTimer.singleShot(0, fail)
    QTimer.singleShot(0, lambda: handled.append("следующее событие"))
    qapp.processEvents()

    # assert: в логе — и сама ошибка, и место, где она случилась
    text = (tmp_path / "sit-tracker.log").read_text(encoding="utf-8")
    assert "RuntimeError: ошибка в обработчике" in text
    assert "in fail" in text
    assert handled == ["следующее событие"]


@linux_only(reason="пояс системы из переменной TZ берётся только в Linux")
def test_time_zone_is_the_one_named_in_system_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    # arrange: пояс системы на время теста задаёт переменная TZ
    monkeypatch.setenv("TZ", "America/New_York")

    # act
    found = find_time_zone()

    # assert
    assert found == ZoneInfo("America/New_York")


@linux_only(reason="пояс системы из переменной TZ берётся только в Linux")
def test_time_zone_is_utc_when_system_one_has_no_known_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # arrange: MSK-3 — не имя, а правило «на 3 часа впереди UTC»; правил программа не разбирает,
    # потому что ZoneInfo открывает пояс только по имени
    monkeypatch.setenv("TZ", "MSK-3")

    # act
    found = find_time_zone()

    # assert
    assert found == ZoneInfo("UTC")
