"""Выгрузка журнала в CSV."""

from datetime import tzinfo
from pathlib import Path

from sit_tracker.journal import Journal


def export_csv(journal: Journal, folder: Path, tz: tzinfo) -> None:
    """Пишет в папку folder файлы periods.csv и wellbeing.csv с местным временем пояса tz.

    Текущий, ещё не закрытый период не выгружается.
    """
    raise NotImplementedError
