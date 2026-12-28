"""Журнал: что записано в базу, итоги дня и открытие базы после сбоя или другой версии.

Записанное читает отдельное подключение, пока журнал открыт.
"""

import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from sit_tracker.journal import DayTotals, Journal, SchemaTooNewError
from sit_tracker.presence import Reason, State, Transition

SITTING, AWAY, PAUSED = State.SITTING, State.AWAY, State.PAUSED
MOSCOW, BERLIN = ZoneInfo("Europe/Moscow"), ZoneInfo("Europe/Berlin")


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "journal.db"


@pytest.fixture
def journal(db_path: Path) -> Iterator[Journal]:
    with closing(Journal(db_path)) as journal:
        yield journal


def connect_reader(path: Path) -> sqlite3.Connection:
    """Подключение другой программы: только чтение, транзакции начинаются вручную."""
    return sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, isolation_level=None)


def read(path: Path, query: str) -> list[tuple[Any, ...]]:
    """Строки запроса через отдельное подключение."""
    with closing(connect_reader(path)) as reader:
        return reader.execute(query).fetchall()


def moscow(day: int, hour: int, minute: int = 0) -> float:
    """Секунды Unix для московского времени в декабре 2026 года."""
    return datetime(2026, 12, day, hour, minute, tzinfo=MOSCOW).timestamp()


def test_periods_form_a_chain_and_closed_one_keeps_reason(journal: Journal, db_path: Path) -> None:
    # arrange
    journal.start(0, limit_s=1800)

    # act
    journal.apply(Transition(600, Reason.LEFT, AWAY), limit_s=1800)
    journal.apply(Transition(900, Reason.RETURNED, SITTING), limit_s=1800)

    # assert
    assert read(
        db_path, "SELECT kind, started_at, ended_at, end_reason FROM periods ORDER BY id"
    ) == [
        ("sitting", 0, 600, "left"),
        ("away", 600, 900, "returned"),
        ("sitting", 900, None, None),
    ]


def test_quit_closes_period_and_opens_no_other(journal: Journal, db_path: Path) -> None:
    # arrange
    journal.start(0, limit_s=1800)

    # act
    journal.apply(Transition(600, Reason.QUIT, None), limit_s=1800)

    # assert
    assert read(db_path, "SELECT kind, started_at, ended_at, end_reason FROM periods") == [
        ("sitting", 0, 600, "quit")
    ]


def test_false_return_leaves_one_unbroken_absence(journal: Journal, db_path: Path) -> None:
    # arrange: в 10:15 камера ошибочно увидела вернувшегося человека
    journal.start(moscow(26, 10, 0), limit_s=1800)
    journal.apply(Transition(moscow(26, 10, 10), Reason.LEFT, AWAY), limit_s=1800)
    journal.apply(Transition(moscow(26, 10, 15), Reason.RETURNED_CAMERA, SITTING), limit_s=1800)

    # act: уход записан тем же моментом, то есть человек не возвращался
    journal.apply(Transition(moscow(26, 10, 15), Reason.LEFT, AWAY), limit_s=1800)

    # assert
    assert read(
        db_path, "SELECT kind, started_at, ended_at, end_reason FROM periods ORDER BY id"
    ) == [
        ("sitting", moscow(26, 10, 0), moscow(26, 10, 10), "left"),
        ("away", moscow(26, 10, 10), None, None),
    ]
    assert journal.day_totals(date(2026, 12, 26), MOSCOW, now=moscow(26, 11)) == DayTotals(
        sat_s=10 * 60, stood=1
    )


def test_crash_soon_after_false_return_keeps_whole_absence(journal: Journal, db_path: Path) -> None:
    # arrange: в 900 камера ошибочно увидела вернувшегося, и до следующего alive программу убили
    journal.start(0, limit_s=1800)
    journal.apply(Transition(600, Reason.LEFT, AWAY), limit_s=1800)
    journal.alive(840)
    journal.apply(Transition(900, Reason.RETURNED_CAMERA, SITTING), limit_s=1800)
    journal.apply(Transition(900, Reason.LEFT, AWAY), limit_s=1800)

    # act
    with closing(Journal(db_path)):
        periods = read(
            db_path, "SELECT kind, started_at, ended_at, end_reason FROM periods ORDER BY id"
        )

    # assert: конец 900, а не 840 — до 900 отсутствие уже было записано
    assert periods == [("sitting", 0, 600, "left"), ("away", 600, 900, "crash")]


def test_zero_length_sitting_between_pause_and_absence_is_dropped(
    journal: Journal, db_path: Path
) -> None:
    # arrange: пауза кончилась по времени, и программа решила, что человек сидит
    journal.start(0, limit_s=1800)
    journal.apply(Transition(600, Reason.PAUSE, PAUSED), limit_s=1800)
    journal.apply(Transition(2400, Reason.RESUME, SITTING), limit_s=1800)

    # act: уход записан тем же моментом, сидения не было
    journal.apply(Transition(2400, Reason.LEFT, AWAY), limit_s=1800)

    # assert
    assert read(
        db_path, "SELECT kind, started_at, ended_at, end_reason FROM periods ORDER BY id"
    ) == [
        ("sitting", 0, 600, "pause"),
        ("paused", 600, 2400, "resume"),
        ("away", 2400, None, None),
    ]


def test_absence_from_previous_run_is_not_continued(journal: Journal, db_path: Path) -> None:
    # arrange: программу убили во время отсутствия
    journal.start(0, limit_s=1800)
    journal.apply(Transition(600, Reason.LEFT, AWAY), limit_s=1800)
    journal.alive(3000)

    # act: после запуска человек сразу ушёл, сидения не было
    with closing(Journal(db_path)) as restarted:
        restarted.start(5000, limit_s=1800)
        restarted.apply(Transition(5000, Reason.LEFT, AWAY), limit_s=1800)
        periods = read(
            db_path, "SELECT kind, started_at, ended_at, end_reason FROM periods ORDER BY id"
        )

    # assert: с 3000 до 5000 программа не работала
    assert periods == [
        ("sitting", 0, 600, "left"),
        ("away", 600, 3000, "crash"),
        ("away", 5000, None, None),
    ]


def test_after_crash_period_ends_at_last_alive_call(journal: Journal, db_path: Path) -> None:
    # arrange: программу убили после второго alive, поэтому её журнал остался незакрытым
    journal.start(0, limit_s=1800)
    journal.apply(Transition(600, Reason.LEFT, AWAY), limit_s=1800)
    journal.apply(Transition(900, Reason.RETURNED, SITTING), limit_s=1800)
    journal.alive(1200)
    journal.alive(1440)

    # act: новый запуск уже с другим порогом
    with closing(Journal(db_path)) as restarted:
        restarted.start(5000, limit_s=600)
        periods = read(
            db_path,
            "SELECT kind, started_at, ended_at, end_reason, limit_s FROM periods ORDER BY id",
        )

    # assert
    assert periods == [
        ("sitting", 0, 600, "left", 1800),
        ("away", 600, 900, "returned", 1800),
        ("sitting", 900, 1440, "crash", 1800),
        ("sitting", 5000, None, None, 600),
    ]


def test_absence_without_alive_before_crash_is_dropped_and_not_counted_as_standing_up(
    journal: Journal, db_path: Path
) -> None:
    # arrange: программу убили сразу после записи ухода, до первого alive
    journal.start(moscow(26, 10, 0), limit_s=1800)
    journal.apply(Transition(moscow(26, 10, 10), Reason.LEFT, AWAY), limit_s=1800)

    # act
    with closing(Journal(db_path)) as restarted:
        totals = restarted.day_totals(date(2026, 12, 26), MOSCOW, now=moscow(26, 12))
        kinds = read(db_path, "SELECT kind FROM periods")

    # assert: от отсутствия известно только начало, а период нулевой длины не хранится
    assert kinds == [("sitting",)]
    assert totals == DayTotals(sat_s=10 * 60, stood=0)


def test_sitting_through_midnight_is_one_period_split_between_local_days(
    journal: Journal, db_path: Path
) -> None:
    # arrange
    journal.start(moscow(26, 23, 0), limit_s=1800)
    journal.apply(Transition(moscow(27, 1, 0), Reason.LEFT, AWAY), limit_s=1800)

    # act
    totals = {
        day: journal.day_totals(date(2026, 12, day), MOSCOW, now=moscow(27, 9)) for day in (26, 27)
    }

    # assert: встал уже 27-го
    assert totals == {
        26: DayTotals(sat_s=60 * 60, stood=0),
        27: DayTotals(sat_s=60 * 60, stood=1),
    }
    assert read(db_path, "SELECT started_at, ended_at FROM periods WHERE kind = 'sitting'") == [
        (moscow(26, 23, 0), moscow(27, 1, 0))
    ]


def test_overnight_absence_counts_as_standing_up_only_on_day_it_began(journal: Journal) -> None:
    # arrange
    journal.start(moscow(26, 22, 0), limit_s=1800)
    journal.apply(Transition(moscow(26, 23, 0), Reason.LEFT, AWAY), limit_s=1800)
    journal.apply(Transition(moscow(27, 9, 0), Reason.RETURNED, SITTING), limit_s=1800)

    # act
    totals = {
        day: journal.day_totals(date(2026, 12, day), MOSCOW, now=moscow(27, 9, 30))
        for day in (26, 27)
    }

    # assert
    assert totals == {
        26: DayTotals(sat_s=60 * 60, stood=1),
        27: DayTotals(sat_s=30 * 60, stood=0),
    }


def test_day_with_clock_change_lasts_until_its_own_midnight(journal: Journal) -> None:
    # arrange: 25 октября в Берлине 25 часов, часы переводят назад
    journal.start(datetime(2026, 10, 25, 23, 0, tzinfo=BERLIN).timestamp(), limit_s=1800)
    midnight = datetime(2026, 10, 26, 0, 0, tzinfo=BERLIN).timestamp()
    journal.apply(Transition(midnight, Reason.QUIT, None), limit_s=1800)

    # act
    totals = journal.day_totals(date(2026, 10, 25), BERLIN, now=midnight)

    # assert
    assert totals == DayTotals(sat_s=60 * 60, stood=0)


def test_open_sitting_through_midnight_counts_until_midnight_and_then_until_now(
    journal: Journal,
) -> None:
    # arrange
    journal.start(moscow(26, 23, 0), limit_s=1800)

    # act
    totals = {
        day: journal.day_totals(date(2026, 12, day), MOSCOW, now=moscow(27, 0, 30))
        for day in (26, 27)
    }

    # assert
    assert totals == {
        26: DayTotals(sat_s=60 * 60, stood=0),
        27: DayTotals(sat_s=30 * 60, stood=0),
    }


def test_day_totals_count_only_sitting_time_and_only_absences_as_standing_up(
    journal: Journal,
) -> None:
    # arrange: сидел 30 + 10 + 20 минут, между ними пауза и отсутствие, в конце второе отсутствие
    journal.start(moscow(26, 10, 0), limit_s=1800)
    journal.apply(Transition(moscow(26, 10, 30), Reason.PAUSE, PAUSED), limit_s=1800)
    journal.apply(Transition(moscow(26, 11, 0), Reason.RESUME, SITTING), limit_s=1800)
    journal.apply(Transition(moscow(26, 11, 10), Reason.LEFT, AWAY), limit_s=1800)
    journal.apply(Transition(moscow(26, 11, 25), Reason.RETURNED, SITTING), limit_s=1800)
    journal.apply(Transition(moscow(26, 11, 45), Reason.LEFT, AWAY), limit_s=1800)

    # act
    totals = journal.day_totals(date(2026, 12, 26), MOSCOW, now=moscow(26, 13))

    # assert
    assert totals == DayTotals(sat_s=60 * 60, stood=2)


def test_journal_is_written_while_other_program_is_in_the_middle_of_reading(
    journal: Journal, db_path: Path
) -> None:
    # arrange: другая программа начала читать и до COMMIT не закончила
    journal.start(0, limit_s=1800)
    with closing(connect_reader(db_path)) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT kind FROM periods").fetchall()

        # act
        journal.apply(Transition(600, Reason.LEFT, AWAY), limit_s=1800)
        reader.execute("COMMIT")
        kinds = reader.execute("SELECT kind FROM periods ORDER BY id").fetchall()

    # assert
    assert kinds == [("sitting",), ("away",)]


def test_database_of_newer_version_is_refused_and_left_untouched(
    tmp_path: Path, db_path: Path
) -> None:
    # arrange: программу новой версии убили, и её последние записи остались в файле -wal
    wal_path = tmp_path / "journal.db-wal"
    with closing(sqlite3.connect(tmp_path / "newer.db")) as newer:
        newer.execute("PRAGMA journal_mode = WAL")
        newer.execute("PRAGMA user_version = 99")
        newer.execute("CREATE TABLE future (x)")
        shutil.copy(tmp_path / "newer.db", db_path)
        shutil.copy(tmp_path / "newer.db-wal", wal_path)
    before = {path.name: path.read_bytes() for path in (db_path, wal_path)}

    # act
    with pytest.raises(SchemaTooNewError, match=r"journal\.db.*новой версией.*99"):
        Journal(db_path)

    # assert
    assert {path.name: path.read_bytes() for path in (db_path, wal_path)} == before


def test_reaction_is_written_to_its_own_reminder(journal: Journal, db_path: Path) -> None:
    # arrange
    first = journal.add_reminder(1800, sat_s=1790, limit_s=1500, mode="escalating", level="notify")
    journal.add_reminder(2100, sat_s=2090, limit_s=1500, mode="escalating", level="sound")

    # act
    journal.set_reaction(first, "snoozed")

    # assert
    assert read(
        db_path, "SELECT at, sat_s, limit_s, mode, level, reaction FROM reminders ORDER BY id"
    ) == [
        (1800, 1790, 1500, "escalating", "notify", "snoozed"),
        (2100, 2090, 1500, "escalating", "sound", "none"),
    ]


def test_camera_checks_are_recorded_with_and_without_confidence(
    journal: Journal, db_path: Path
) -> None:
    # act
    journal.add_check(120, "person", confidence=0.93, seconds=1.5)
    journal.add_check(180, "busy", confidence=None, seconds=0.25)

    # assert
    assert read(
        db_path, "SELECT at, result, confidence, seconds FROM camera_checks ORDER BY at"
    ) == [(120, "person", 0.93, 1.5), (180, "busy", None, 0.25)]


def test_each_setting_is_recorded_as_its_own_row(journal: Journal, db_path: Path) -> None:
    # act
    journal.log_settings(300, {"limit_min": "45", "mode": "hard"})

    # assert
    assert read(db_path, "SELECT at, name, value FROM settings_history ORDER BY name") == [
        (300, "limit_min", "45"),
        (300, "mode", "hard"),
    ]


def test_second_wellbeing_answer_replaces_first_for_same_day_only(
    journal: Journal, db_path: Path
) -> None:
    # arrange
    journal.set_wellbeing(date(2026, 12, 25), back=1, neck=2, head=3, at=1000)
    journal.set_wellbeing(date(2026, 12, 26), back=4, neck=5, head=6, at=2000)

    # act
    journal.set_wellbeing(date(2026, 12, 26), back=7, neck=0, head=10, at=2060)

    # assert
    assert read(
        db_path, "SELECT day, back, neck, head, answered_at FROM wellbeing ORDER BY day"
    ) == [("2026-12-25", 1, 2, 3, 1000), ("2026-12-26", 7, 0, 10, 2060)]


def test_last_asked_is_none_before_first_evening_question(journal: Journal) -> None:
    # act: вечерний вопрос — о самочувствии, его задают раз в день
    last_asked = journal.last_asked()

    # assert
    assert last_asked is None


def test_day_of_last_evening_question_survives_restart(db_path: Path) -> None:
    # arrange: вечерний вопрос о самочувствии задавали 25-го и 26-го
    with closing(Journal(db_path)) as journal:
        journal.mark_asked(date(2026, 12, 25))
        journal.mark_asked(date(2026, 12, 26))

    # act
    with closing(Journal(db_path)) as restarted:
        last_asked = restarted.last_asked()

    # assert
    assert last_asked == date(2026, 12, 26)
