"""Выгрузка в CSV: точные строки periods.csv и wellbeing.csv."""

from collections.abc import Iterator
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from sit_tracker.export import export_csv
from sit_tracker.journal import Journal
from sit_tracker.presence import Reason, State, Transition

SITTING, AWAY, PAUSED = State.SITTING, State.AWAY, State.PAUSED
MOSCOW = ZoneInfo("Europe/Moscow")


@pytest.fixture
def journal(tmp_path: Path) -> Iterator[Journal]:
    with closing(Journal(tmp_path / "journal.db")) as journal:
        yield journal


def moscow(hour: int, minute: int, second: float = 0) -> float:
    """Секунды Unix для московского времени 26 декабря 2026 года."""
    return datetime(2026, 12, 26, hour, minute, tzinfo=MOSCOW).timestamp() + second


def read_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def test_closed_periods_are_exported_and_open_one_is_not(journal: Journal, tmp_path: Path) -> None:
    # arrange: последний период, отсутствие с 11:17, ещё не закрыт
    journal.start(moscow(10, 0, 0.25), limit_s=30 * 60)
    journal.apply(Transition(moscow(10, 41, 0.25), Reason.LEFT, AWAY), limit_s=30 * 60)
    journal.apply(Transition(moscow(10, 46, 0.25), Reason.PAUSE, PAUSED), limit_s=30 * 60)
    journal.apply(Transition(moscow(11, 16, 20), Reason.RESUME, SITTING), limit_s=30 * 60)
    journal.apply(Transition(moscow(11, 17, 0), Reason.LEFT, AWAY), limit_s=30 * 60)

    # act
    export_csv(journal, tmp_path, MOSCOW)

    # assert
    assert read_lines(tmp_path / "periods.csv") == [
        "вид,начало,конец,длительность_мин,превышение_мин,чем_закончился",
        "сидит,2026-12-26T10:00:00+03:00,2026-12-26T10:41:00+03:00,41.0,11.0,left",
        "отсутствует,2026-12-26T10:41:00+03:00,2026-12-26T10:46:00+03:00,5.0,,pause",
        "пауза,2026-12-26T10:46:00+03:00,2026-12-26T11:16:20+03:00,30.3,,resume",
        "сидит,2026-12-26T11:16:20+03:00,2026-12-26T11:17:00+03:00,0.7,0.0,left",
    ]


def test_excess_is_counted_from_limit_in_force_when_sitting_ended(
    journal: Journal, tmp_path: Path
) -> None:
    # arrange: порог меняли посреди сидения — в первом с 30 минут на 10, во втором с 10 на 25
    journal.start(moscow(10, 0), limit_s=30 * 60)
    journal.apply(Transition(moscow(10, 41), Reason.LEFT, AWAY), limit_s=10 * 60)
    journal.apply(Transition(moscow(11, 0), Reason.RETURNED, SITTING), limit_s=10 * 60)
    journal.apply(Transition(moscow(11, 40), Reason.QUIT, None), limit_s=25 * 60)

    # act
    export_csv(journal, tmp_path, MOSCOW)

    # assert
    assert read_lines(tmp_path / "periods.csv") == [
        "вид,начало,конец,длительность_мин,превышение_мин,чем_закончился",
        "сидит,2026-12-26T10:00:00+03:00,2026-12-26T10:41:00+03:00,41.0,31.0,left",
        "отсутствует,2026-12-26T10:41:00+03:00,2026-12-26T11:00:00+03:00,19.0,,returned",
        "сидит,2026-12-26T11:00:00+03:00,2026-12-26T11:40:00+03:00,40.0,15.0,quit",
    ]


def test_wellbeing_answers_are_exported_by_day(journal: Journal, tmp_path: Path) -> None:
    # arrange
    journal.set_wellbeing(date(2026, 12, 25), back=1, neck=2, head=3, at=1000)
    journal.set_wellbeing(date(2026, 12, 26), back=0, neck=10, head=5, at=2000)

    # act
    export_csv(journal, tmp_path, MOSCOW)

    # assert
    assert read_lines(tmp_path / "wellbeing.csv") == [
        "день,спина,шея,голова",
        "2026-12-25,1,2,3",
        "2026-12-26,0,10,5",
    ]
