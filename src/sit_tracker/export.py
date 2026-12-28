"""Выгрузка журнала в CSV."""

import csv
from collections.abc import Iterable, Sequence
from datetime import datetime, tzinfo
from pathlib import Path

from sit_tracker.journal import FinishedPeriod, Journal
from sit_tracker.presence import State

_KIND_NAMES = {State.SITTING: "сидит", State.AWAY: "отсутствует", State.PAUSED: "пауза"}


def export_csv(journal: Journal, folder: Path, tz: tzinfo) -> None:
    """Пишет в папку folder файлы periods.csv и wellbeing.csv с местным временем пояса tz.

    Текущий, ещё не закрытый период не выгружается.
    """
    _write(
        folder / "periods.csv",
        ["вид", "начало", "конец", "длительность_мин", "превышение_мин", "чем_закончился"],
        [_period_row(period, tz) for period in journal.finished_periods()],
    )
    _write(
        folder / "wellbeing.csv",
        ["день", "спина", "шея", "голова"],
        [
            (answer.day.isoformat(), answer.back, answer.neck, answer.head)
            for answer in journal.wellbeing_answers()
        ],
    )


def _period_row(period: FinishedPeriod, tz: tzinfo) -> list[str]:
    duration = period.ended_at - period.started_at
    excess = max(0.0, duration - period.limit_s)
    return [
        _KIND_NAMES[period.kind],
        _local_time(period.started_at, tz),
        _local_time(period.ended_at, tz),
        _minutes(duration),
        _minutes(excess) if period.kind is State.SITTING else "",
        period.end_reason,
    ]


def _local_time(at: float, tz: tzinfo) -> str:
    return datetime.fromtimestamp(at, tz).isoformat(timespec="seconds")


def _minutes(seconds: float) -> str:
    return f"{seconds / 60:.1f}"


def _write(path: Path, header: Sequence[str], rows: Iterable[Sequence[object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(header)
        writer.writerows(rows)
