"""Общее для тестов: отметки систем, московское время, чтение и сбой журнала, обрыв связи."""

import io
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from sit_tracker.presence import State

SITTING, AWAY, PAUSED = State.SITTING, State.AWAY, State.PAUSED
MOSCOW = ZoneInfo("Europe/Moscow")

linux_only = partial(pytest.mark.skipif, sys.platform == "win32")
windows_only = partial(pytest.mark.skipif, sys.platform != "win32")


def moscow(day: int, hour: int, minute: int = 0) -> float:
    """Секунды Unix для московского времени в декабре 2026 года."""
    return datetime(2026, 12, day, hour, minute, tzinfo=MOSCOW).timestamp()


def connect_reader(path: Path) -> sqlite3.Connection:
    """Подключение другой программы: только чтение, транзакции начинаются вручную."""
    return sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, isolation_level=None)


def read(path: Path, query: str) -> list[tuple[Any, ...]]:
    """Строки запроса через отдельное подключение."""
    with closing(connect_reader(path)) as reader:
        return reader.execute(query).fetchall()


@contextmanager
def broken_journal(path: Path) -> Iterator[None]:
    """Сбой журнала: чтение и запись любой таблицы дают sqlite3.OperationalError."""
    with closing(sqlite3.connect(path)) as other:
        tables = other.execute("SELECT name FROM sqlite_schema WHERE type = 'table'").fetchall()
        for (table,) in tables:
            other.execute(f"ALTER TABLE {table} RENAME TO hidden_{table}")
        try:
            yield
        finally:
            for (table,) in tables:
                other.execute(f"ALTER TABLE hidden_{table} RENAME TO {table}")


class BrokenResponse(io.RawIOBase):
    """Ответ сервера, который передаёт начало файла received, а затем обрывается ошибкой error."""

    def __init__(self, received: bytes, error: Exception) -> None:
        self._read_part = Mock(side_effect=[received, error])

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: memoryview) -> int:
        part = self._read_part()
        buffer[: len(part)] = part
        return len(part)
