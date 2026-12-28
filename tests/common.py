"""Общее для тестов: короткие имена состояний, московское время, чтение журнала, обрыв связи."""

import io
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from zoneinfo import ZoneInfo

from sit_tracker.presence import State

SITTING, AWAY, PAUSED = State.SITTING, State.AWAY, State.PAUSED
MOSCOW = ZoneInfo("Europe/Moscow")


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
