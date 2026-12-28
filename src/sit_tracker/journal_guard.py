"""Обращения к журналу, которые не прерывают программу, когда SQLite отвечает ошибкой."""

import logging
import sqlite3
from collections import deque
from collections.abc import Callable
from functools import partial

log = logging.getLogger(__name__)


class JournalGuard:
    """Пишет в журнал и читает из него, переживая его сбои.

    Неудавшаяся запись и все записи после неё ждут retry и выполняются в том же порядке:
    смена состояния, записанная без предыдущей, закрыла бы не тот период.
    """

    def __init__(self) -> None:
        self._unwritten: deque[Callable[[], object]] = deque()
        self._write_failed = False
        self._read_failed = False

    @property
    def behind(self) -> bool:
        """Есть ли записи, которых ещё нет в журнале."""
        return self._write_failed

    @property
    def failing(self) -> bool:
        """Недоступен ли журнал для записи или чтения."""
        return self._write_failed or self._read_failed

    def write[**P](self, record: Callable[P, object], *args: P.args, **kwargs: P.kwargs) -> None:
        """Выполняет запись record сейчас, а если журнал недоступен — в retry."""
        self._unwritten.append(partial(record, *args, **kwargs))
        if not self._write_failed:
            self.retry()

    def retry(self) -> None:
        """Выполняет ждущие записи, пока журнал их принимает."""
        while self._unwritten:
            try:
                self._unwritten[0]()
            except sqlite3.Error:
                # Причина — в доступе к файлу, а не в самой записи: её значения строит
                # программа, и ограничений, которые они нарушили бы, в таблицах нет.
                self._log_first_failure()
                self._write_failed = True
                return
            self._unwritten.popleft()
        if self._write_failed:
            log.info("Журнал снова доступен, отложенное записано")
        self._write_failed = False

    def read[**P, T](
        self, otherwise: T, query: Callable[P, T], *args: P.args, **kwargs: P.kwargs
    ) -> T:
        """Ответ query; otherwise, если журнал недоступен или отстаёт."""
        if self._write_failed:
            return otherwise
        try:
            answer = query(*args, **kwargs)
        except sqlite3.Error:
            self._log_first_failure()
            self._read_failed = True
            return otherwise
        self._read_failed = False
        return answer

    def _log_first_failure(self) -> None:
        # Обращения повторяются каждые несколько секунд: в лог попадает только начало сбоя.
        if not self.failing:
            log.exception("Журнал недоступен")
