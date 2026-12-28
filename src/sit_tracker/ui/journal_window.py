"""Окно журнала: записи за один день."""

from collections.abc import Callable
from datetime import date, datetime, timedelta, tzinfo

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from sit_tracker.export import KIND_NAMES
from sit_tracker.journal import CurrentPeriod, DayRecords, FinishedPeriod, Period
from sit_tracker.ui.texts import (
    APP_NAME,
    REASON_NAMES,
    day_text,
    day_totals_text,
    period_duration_text,
    wellbeing_text,
)

_COLUMNS = ["Вид", "Начало", "Конец", "Длительность", "Сверх порога", "Чем закончился"]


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
        super().__init__()
        self.setWindowTitle(f"{APP_NAME}: журнал")
        self._read_day = read_day
        self._today = today
        self._tz = tz
        self._day = today()
        """День, записи которого показаны."""
        self._follows_today = True
        """Переходить ли на новый день после полуночи."""

        self._title = QLabel(day_text(self._day))
        self._title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._totals = QLabel()
        self._totals.hide()
        self._wellbeing = QLabel()
        self._wellbeing.hide()
        self._unreadable = QLabel("Журнал сейчас не читается, новых записей здесь пока нет")
        self._empty = QLabel("Записей за этот день нет")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.hide()
        self._table = _PeriodTable()
        self._forward = self._create_button("Вперёд", self._open_next_day)
        self._to_today = self._create_button("Сегодня", self._open_today)
        self._arrange()
        self.resize(760, 480)
        self.refresh()

    def _arrange(self) -> None:
        """Раскладывает окно: листание дней, под ним итог дня, ниже записи."""
        days = QHBoxLayout()
        days.addWidget(self._create_button("Назад", self._open_previous_day))
        days.addWidget(self._title, stretch=1)
        days.addWidget(self._forward)
        days.addWidget(self._to_today)
        summary = QHBoxLayout()
        summary.addWidget(self._totals)
        summary.addStretch()
        summary.addWidget(self._wellbeing)
        layout = QVBoxLayout(self)
        layout.addLayout(days)
        layout.addLayout(summary)
        layout.addWidget(self._unreadable)
        layout.addWidget(self._empty, stretch=1)
        layout.addWidget(self._table, stretch=1)

    def _create_button(self, text: str, open_day: Callable[[], None]) -> QPushButton:
        button = QPushButton(text)
        # Иначе Enter в таблице листал бы дни.
        button.setAutoDefault(False)
        button.clicked.connect(open_day)
        return button

    def refresh(self) -> None:
        """Показывает новые записи; прокрутка и выделение остаются на своих периодах.

        Окно, открытое на сегодняшнем дне, после полуночи переходит на новый день.
        """
        self._open_day(self._today() if self._follows_today else self._day)

    def _open_previous_day(self) -> None:
        self._open_day(self._day - timedelta(days=1))

    def _open_next_day(self) -> None:
        self._open_day(self._day + timedelta(days=1))

    def _open_today(self) -> None:
        self._open_day(self._today())

    def _open_day(self, day: date) -> None:
        """Показывает записи дня day; если журнал не читается, остаются прежние."""
        records = self._read_day(day)
        self._unreadable.setVisible(records is None)
        today = self._today()
        if records is not None:
            self._show_records(day, records)
            self._follows_today = day == today
        self._forward.setEnabled(self._day < today)
        self._to_today.setEnabled(self._day < today)

    def _show_records(self, day: date, records: DayRecords) -> None:
        if day != self._day:
            self._table.clear_rows()
        self._day = day
        self._title.setText(day_text(day))
        answer = records.wellbeing
        self._wellbeing.setText("" if answer is None else wellbeing_text(answer))
        self._wellbeing.setVisible(answer is not None)
        self._totals.setText(day_totals_text(records.totals))
        has_records = bool(records.periods)
        self._totals.setVisible(has_records)
        self._table.setVisible(has_records)
        self._empty.setVisible(not has_records)
        self._table.show_rows(
            {period.started_at: self._describe(period) for period in reversed(records.periods)}
        )

    def _describe(self, period: Period) -> list[str]:
        """Строка таблицы для периода."""
        match period:
            case FinishedPeriod():
                end, reason = self._time_text(period.ended_at), REASON_NAMES[period.end_reason]
            case CurrentPeriod():
                end, reason = "сейчас", ""
        return [
            KIND_NAMES[period.kind].capitalize(),
            self._time_text(period.started_at),
            end,
            period_duration_text(period.duration_s),
            period_duration_text(period.excess_s) if period.excess_s else "",
            reason,
        ]

    def _time_text(self, at: float) -> str:
        """Местное время, а если оно из другого дня — с датой."""
        local = datetime.fromtimestamp(at, self._tz)
        return f"{local:%H:%M}" if local.date() == self._day else f"{local:%d.%m %H:%M}"


class _PeriodTable(QTableWidget):
    """Таблица периодов, строки которой меняются, не сдвигая того, что видит человек."""

    def __init__(self) -> None:
        super().__init__(0, len(_COLUMNS))
        self.setHorizontalHeaderLabels(_COLUMNS)
        self.verticalHeader().hide()
        # ResizeToContents пересчитывал бы ширину по всем строкам после каждой ячейки.
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setStretchLastSection(True)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setAlternatingRowColors(True)
        self.setTabKeyNavigation(False)
        # Положение прокрутки здесь — номер верхней видимой строки.
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerItem)
        self._keys: list[float] = []
        """Ключи строк сверху вниз."""

    def clear_rows(self) -> None:
        self.setRowCount(0)
        self._keys = []
        self._update_scroll_bar()

    def show_rows(self, rows: dict[float, list[str]]) -> None:
        """Заменяет строки на rows; строка с тем же ключом остаётся выделенной и на своём месте."""
        top = self.verticalScrollBar().value()
        # Кто смотрит на самый верх, ждёт там новую строку.
        top_key = self._keys[top] if top > 0 else None
        self._change_keys(list(rows))
        for row, texts in enumerate(rows.values()):
            for column, text in enumerate(texts):
                item = self.item(row, column)
                if item is None or item.text() != text:
                    self.setItem(row, column, QTableWidgetItem(text))
        self.resizeColumnsToContents()
        self._update_scroll_bar()
        if top_key in self._keys:
            self.verticalScrollBar().setValue(self._keys.index(top_key))

    def _change_keys(self, keys: list[float]) -> None:
        """Убирает лишние строки и вставляет недостающие, не трогая остальных."""
        for row in reversed(range(len(self._keys))):
            if self._keys[row] not in keys:
                self.removeRow(row)
                del self._keys[row]
        for row, key in enumerate(keys):
            if row == len(self._keys) or self._keys[row] != key:
                self.insertRow(row)
                self._keys.insert(row, key)

    def _update_scroll_bar(self) -> None:
        # Сама Qt сделает это позже, а до тех пор полоса прокрутки помнит прежнее число строк.
        self.doItemsLayout()
