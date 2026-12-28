"""Окно журнала: записи за один день."""

from collections.abc import Callable
from datetime import date, tzinfo

from PySide6.QtWidgets import QDialog

from sit_tracker.journal import DayRecords


class JournalWindow(QDialog):
    """Записи журнала за один местный день; менять в окне ничего нельзя."""

    def __init__(
        self,
        read_day: Callable[[date], DayRecords | None],
        today: Callable[[], date],
        tz: tzinfo,
    ) -> None:
        """Показывает сегодняшний день.

        read_day читает записи за день, None — журнал сейчас не читается; tz — пояс времени.
        """
        raise NotImplementedError

    def refresh(self) -> None:
        """Показывает новые записи; прокрутка и выделение остаются на своих периодах.

        Окно, открытое на сегодняшнем дне, после полуночи переходит на новый день.
        """
        raise NotImplementedError
