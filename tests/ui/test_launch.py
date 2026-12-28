"""Запуск программы внутри процесса тестов: отказ запуска, лог и часовой пояс.

Работу настоящего процесса проверяет tests/test_main.py.
"""

import logging
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtWidgets import QApplication

from common import read
from sit_tracker.__main__ import find_time_zone, launch, start_log
from sit_tracker.journal import Journal
from sit_tracker.settings import data_dir
from ui_common import label_texts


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


def launch_and_leave(application: QApplication) -> tuple[int, str]:
    """Код выхода и всё, что программа показала в окнах, прежде чем её попросили закрыться."""
    shown: list[str] = []

    def read_and_leave() -> None:
        for window in application.topLevelWidgets():
            shown.extend(label_texts(window))
        application.closeAllWindows()
        application.quit()

    QTimer.singleShot(0, read_and_leave)
    code = launch(application)
    return code, "\n".join(shown)


def test_damaged_journal_is_reported_and_left_as_is(qapp: QApplication) -> None:
    # arrange
    db = data_dir() / "journal.db"
    db.write_bytes(b"not a database, but the only copy of it" * 100)

    # act
    code, message = launch_and_leave(qapp)

    # assert
    assert code == 1
    assert f"Журнал {db} испорчен" in message
    assert "sqlite3.DatabaseError" in (data_dir() / "sit-tracker.log").read_text(encoding="utf-8")
    assert db.read_bytes() == b"not a database, but the only copy of it" * 100


def test_journal_of_newer_program_is_reported_and_left_as_is(qapp: QApplication) -> None:
    # arrange
    db = data_dir() / "journal.db"
    with closing(sqlite3.connect(db)) as newer:
        newer.execute("PRAGMA user_version = 2")
    before = db.read_bytes()

    # act
    code, message = launch_and_leave(qapp)

    # assert
    assert code == 1
    assert "Обновите программу" in message
    assert db.read_bytes() == before


def test_journal_locked_by_other_program_is_not_called_damaged(qapp: QApplication) -> None:
    # arrange: после сбоя период остался открытым, и при запуске его нужно закрыть
    db = data_dir() / "journal.db"
    with closing(Journal(db)) as crashed:
        crashed.start(1000, limit_s=1800)

    # act
    with closing(sqlite3.connect(db, isolation_level=None)) as other_program:
        other_program.execute("BEGIN IMMEDIATE")
        code, message = launch_and_leave(qapp)

    # assert
    assert code == 1
    assert f"Журнал {db} не открылся" in message
    assert "испорчен" not in message
    assert read(db, "SELECT started_at, ended_at FROM periods") == [(1000, None)]


def test_program_does_not_start_when_lock_cannot_be_created(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    # arrange: замок не занят другой копией, а не создан, например, на полном диске
    monkeypatch.setattr(QLockFile, "tryLock", lambda *_: False)

    # act
    code, message = launch_and_leave(qapp)

    # assert
    assert code == 1
    assert "sit-tracker.lock" in message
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


@pytest.mark.parametrize(
    ("system_zone", "expected"),
    [
        pytest.param("America/New_York", ZoneInfo("America/New_York"), id="known_name"),
        pytest.param("MSK-3", ZoneInfo("UTC"), id="not_a_name"),
    ],
)
def test_time_zone_is_found_by_system_name(
    monkeypatch: pytest.MonkeyPatch, system_zone: str, expected: ZoneInfo
) -> None:
    # arrange: переменная TZ важнее, чем /etc/localtime
    monkeypatch.setenv("TZ", system_zone)

    # act
    found = find_time_zone()

    # assert
    assert found == expected
