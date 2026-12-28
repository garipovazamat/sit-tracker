"""Журнал: периоды, предупреждения, проверки камерой, самочувствие и история настроек в SQLite."""

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo
from pathlib import Path
from typing import NamedTuple

from sit_tracker.presence import Reason, State, Transition

_SCHEMA_VERSION = 1
_CREATE_SCHEMA = f"""
BEGIN;
CREATE TABLE periods (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, started_at REAL NOT NULL,
  ended_at REAL, end_reason TEXT, limit_s REAL NOT NULL, last_alive_at REAL NOT NULL);
CREATE TABLE reminders (id INTEGER PRIMARY KEY, at REAL NOT NULL, sat_s REAL NOT NULL,
  limit_s REAL NOT NULL, mode TEXT NOT NULL, level TEXT NOT NULL,
  reaction TEXT NOT NULL DEFAULT 'none');
CREATE TABLE camera_checks (at REAL NOT NULL, result TEXT NOT NULL, confidence REAL, seconds REAL);
CREATE TABLE wellbeing (day TEXT PRIMARY KEY, back INTEGER, neck INTEGER, head INTEGER,
  answered_at REAL);
CREATE TABLE settings_history (at REAL NOT NULL, name TEXT NOT NULL, value TEXT NOT NULL);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
PRAGMA user_version = {_SCHEMA_VERSION};
COMMIT;
"""
"""Таблицы читают и другие программы, поэтому менять их можно только вместе с версией схемы."""
_LAST_ASKED = "last_asked"
"""Ключ meta: день последнего вечернего вопроса."""
_LOCK_WAIT_S = 0.5
"""Сколько ждать, пока другая программа закончит запись: на это время замирает интерфейс."""


_TOUCHES_DAY = "started_at < :day_end AND COALESCE(ended_at, :now) > :day_start"
"""Условие SQL: период хотя бы частью попал в местный день из _day_bounds."""


class SchemaTooNewError(Exception):
    """Базу создала более новая версия программы."""


@dataclass(frozen=True)
class FinishedPeriod:
    """Закрытый период; моменты в секундах Unix."""

    kind: State
    started_at: float
    ended_at: float
    end_reason: Reason
    limit_s: float
    """Порог предупреждения в секундах на момент конца периода; после сбоя — на момент начала."""

    @property
    def duration_s(self) -> float:
        return self.ended_at - self.started_at

    @property
    def excess_s(self) -> float | None:
        """На сколько секунд сидение превысило порог; None — это не сидение."""
        return _count_excess(self.kind, self.duration_s, self.limit_s)


@dataclass(frozen=True)
class CurrentPeriod:
    """Период, который ещё идёт; моменты в секундах Unix."""

    kind: State
    started_at: float
    now: float
    """Момент, на который прочитан журнал."""
    limit_s: float
    """Порог предупреждения в секундах на момент now."""

    @property
    def duration_s(self) -> float:
        return self.now - self.started_at

    @property
    def excess_s(self) -> float | None:
        """На сколько секунд сидение превысило порог; None — это не сидение."""
        return _count_excess(self.kind, self.duration_s, self.limit_s)


@dataclass(frozen=True)
class WellbeingAnswer:
    """Ответ на вечерний вопрос: 0 — не болит, 10 — болит очень сильно."""

    day: date
    back: int
    neck: int
    head: int


class DayTotals(NamedTuple):
    """Итоги местного дня."""

    sat_s: float
    """Секунды сидения."""
    stood: int
    """Сколько раз человек вставал: число отсутствий, начавшихся в этот день."""


@dataclass(frozen=True)
class DayRecords:
    """Записи журнала, относящиеся к одному местному дню."""

    periods: list[FinishedPeriod | CurrentPeriod]
    """Периоды, хотя бы частью попавшие в этот день, целиком и по порядку."""
    totals: DayTotals
    wellbeing: WellbeingAnswer | None
    """Ответ на вечерний вопрос этого дня; None — ответа нет."""


class Journal:
    """Журнал в одном файле SQLite, который другие программы могут читать во время записи.

    Каждая запись сохраняется сразу. Моменты — секунды Unix.
    """

    def __init__(self, path: Path) -> None:
        """Открывает журнал или создаёт новый и закрывает период, прерванный сбоем программы.

        Такой период кончается последним alive или последней сменой состояния — что позже.
        Базу более новой версии не меняет: SchemaTooNewError.
        """
        self._db = _open_database(path)
        self._end_crashed_period()

    def start(self, at: float, limit_s: float) -> None:
        """Начинает первый после запуска программы период: человек сидит."""
        with self._db:
            self._begin_period(State.SITTING, at, limit_s)

    def apply(self, t: Transition, limit_s: float) -> None:
        """Закрывает текущий период и начинает следующий; limit_s — порог, действующий при смене.

        Период нулевой длины исчезает бесследно: если до и после него состояние одно и то же,
        прежний период продолжается.
        """
        with self._db:
            kept = self._end_period(t.at, t.reason, limit_s)
            if t.to is None:
                return
            if kept or not self._resume_period(t.to, t.at):
                self._begin_period(t.to, t.at, limit_s)

    def alive(self, at: float) -> None:
        """Запоминает момент, которым закроется текущий период, если программа завершится сбоем."""
        with self._db:
            self._db.execute("UPDATE periods SET last_alive_at = ? WHERE ended_at IS NULL", (at,))

    def add_reminder(self, at: float, sat_s: float, limit_s: float, mode: str, level: str) -> int:
        """Записывает предупреждение и возвращает его номер."""
        with self._db:
            (reminder_id,) = self._db.execute(
                "INSERT INTO reminders (at, sat_s, limit_s, mode, level) VALUES (?, ?, ?, ?, ?)"
                " RETURNING id",
                (at, sat_s, limit_s, mode, level),
            ).fetchone()
        return int(reminder_id)

    def set_reaction(self, reminder_id: int, reaction: str) -> None:
        """Записывает реакцию на предупреждение: snoozed — отложил, stood — встал."""
        with self._db:
            self._db.execute(
                "UPDATE reminders SET reaction = ? WHERE id = ?", (reaction, reminder_id)
            )

    def add_check(self, at: float, result: str, confidence: float | None, seconds: float) -> None:
        """Записывает проверку камерой, которая длилась seconds."""
        with self._db:
            self._db.execute(
                "INSERT INTO camera_checks (at, result, confidence, seconds) VALUES (?, ?, ?, ?)",
                (at, result, confidence, seconds),
            )

    def log_settings(self, at: float, values: dict[str, str]) -> None:
        """Записывает новые значения настроек."""
        with self._db:
            self._db.executemany(
                "INSERT INTO settings_history (at, name, value) VALUES (?, ?, ?)",
                [(at, name, value) for name, value in values.items()],
            )

    def set_wellbeing(self, day: date, back: int, neck: int, head: int, at: float) -> None:
        """Записывает ответ на вечерний вопрос вместо прежнего ответа за этот день."""
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO wellbeing (day, back, neck, head, answered_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (day.isoformat(), back, neck, head, at),
            )

    def last_asked(self) -> date | None:
        """День, когда вечерний вопрос задавали в последний раз; None — ещё не задавали."""
        row = self._db.execute("SELECT value FROM meta WHERE key = ?", (_LAST_ASKED,)).fetchone()
        return None if row is None else date.fromisoformat(row[0])

    def mark_asked(self, day: date) -> None:
        """Запоминает день, когда задан вечерний вопрос."""
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (_LAST_ASKED, day.isoformat()),
            )

    def day_totals(self, day: date, tz: tzinfo, now: float) -> DayTotals:
        """Итоги местного дня; незакрытое сидение считается до момента now."""
        sat_s, stood = self._db.execute(
            f"""
            SELECT
              TOTAL(MIN(COALESCE(ended_at, :now), :day_end) - MAX(started_at, :day_start))
                FILTER (WHERE kind = :sitting),
              COUNT(*) FILTER (WHERE kind = :away AND started_at >= :day_start)
            FROM periods
            WHERE {_TOUCHES_DAY}
            """,
            _day_bounds(day, tz, now) | {"sitting": State.SITTING, "away": State.AWAY},
        ).fetchone()
        return DayTotals(sat_s, stood)

    def day_records(self, day: date, tz: tzinfo, now: float, limit_s: float) -> DayRecords:
        """Записи за местный день; незакрытый период длится до now, его порог — limit_s."""
        rows = self._db.execute(
            "SELECT kind, started_at, ended_at, end_reason, limit_s FROM periods"
            f" WHERE {_TOUCHES_DAY} ORDER BY id",
            _day_bounds(day, tz, now),
        )
        periods = [
            CurrentPeriod(State(kind), started_at, now, limit_s)
            if ended_at is None
            else FinishedPeriod(State(kind), started_at, ended_at, Reason(end_reason), end_limit_s)
            for kind, started_at, ended_at, end_reason, end_limit_s in rows
        ]
        return DayRecords(periods, self.day_totals(day, tz, now), self.wellbeing_answer(day))

    def wellbeing_answer(self, day: date) -> WellbeingAnswer | None:
        """Ответ на вечерний вопрос дня day; None — ответа нет."""
        row = self._db.execute(
            "SELECT back, neck, head FROM wellbeing WHERE day = ?", (day.isoformat(),)
        ).fetchone()
        return None if row is None else WellbeingAnswer(day, *row)

    def finished_periods(self) -> list[FinishedPeriod]:
        """Все закрытые периоды по порядку."""
        rows = self._db.execute(
            "SELECT kind, started_at, ended_at, end_reason, limit_s FROM periods"
            " WHERE ended_at IS NOT NULL ORDER BY id"
        )
        return [
            FinishedPeriod(State(kind), started_at, ended_at, Reason(end_reason), limit_s)
            for kind, started_at, ended_at, end_reason, limit_s in rows
        ]

    def wellbeing_answers(self) -> list[WellbeingAnswer]:
        """Все ответы на вечерний вопрос по дням."""
        rows = self._db.execute("SELECT day, back, neck, head FROM wellbeing ORDER BY day")
        return [
            WellbeingAnswer(date.fromisoformat(day), back, neck, head)
            for day, back, neck, head in rows
        ]

    def close(self) -> None:
        """Закрывает файл журнала; текущий период остаётся незакрытым."""
        self._db.close()

    def _end_crashed_period(self) -> None:
        """Закрывает период, оставшийся открытым после сбоя, последним известным моментом."""
        with self._db:
            crashed = self._db.execute(
                "SELECT last_alive_at, limit_s FROM periods WHERE ended_at IS NULL"
            ).fetchone()
            if crashed is not None:
                last_alive_at, limit_s = crashed
                self._end_period(last_alive_at, Reason.CRASH, limit_s)

    def _begin_period(self, kind: State, at: float, limit_s: float) -> None:
        self._db.execute(
            "INSERT INTO periods (kind, started_at, limit_s, last_alive_at) VALUES (?, ?, ?, ?)",
            (kind, at, limit_s, at),
        )

    def _end_period(self, at: float, reason: Reason, limit_s: float) -> bool:
        """Закрывает текущий период; False — он был нулевой длины и удалён."""
        self._db.execute("DELETE FROM periods WHERE ended_at IS NULL AND started_at = ?", (at,))
        ended = self._db.execute(
            "UPDATE periods SET ended_at = ?, end_reason = ?, limit_s = ? WHERE ended_at IS NULL",
            (at, reason, limit_s),
        )
        return ended.rowcount > 0

    def _resume_period(self, kind: State, at: float) -> bool:
        """Снова открывает период вида kind, закрытый в момент at; False — такого нет."""
        resumed = self._db.execute(
            "UPDATE periods SET ended_at = NULL, end_reason = NULL,"
            " last_alive_at = MAX(last_alive_at, ended_at) WHERE kind = ? AND ended_at = ?",
            (kind, at),
        )
        return resumed.rowcount > 0


def _open_database(path: Path) -> sqlite3.Connection:
    """Подключается к базе; в новом файле создаёт таблицы, базу более новой версии отклоняет."""
    db = sqlite3.connect(path, timeout=_LOCK_WAIT_S)
    (version,) = db.execute("PRAGMA user_version").fetchone()
    if version > _SCHEMA_VERSION:
        # Иначе закрытие перенесёт в файл базы записи из -wal, оставшегося от убитой программы.
        db.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
        db.close()
        raise SchemaTooNewError(
            f"Журнал {path} создан более новой версией программы: версия базы {version}, "
            f"эта программа знает только {_SCHEMA_VERSION}. Обновите программу."
        )
    if version == 0:  # новый файл: SQLite начинает с нулевой версии
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(_CREATE_SCHEMA)
    return db


def _count_excess(kind: State, duration_s: float, limit_s: float) -> float | None:
    return max(0.0, duration_s - limit_s) if kind is State.SITTING else None


def _day_bounds(day: date, tz: tzinfo, now: float) -> dict[str, float | str]:
    """Параметры условия _TOUCHES_DAY."""
    return {
        "day_start": _midnight(day, tz),
        "day_end": _midnight(day + timedelta(days=1), tz),
        "now": now,
    }


def _midnight(day: date, tz: tzinfo) -> float:
    """Начало местного дня в секундах Unix."""
    return datetime.combine(day, time.min, tz).timestamp()
