"""Окно журнала: таблица дня словами, листание дней, обновление и недоступный журнал.

Журнал здесь — словарь записей по дням; None вместо записей — журнал не читается.
"""

from datetime import date
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QTableWidget

from common import AWAY, MOSCOW, PAUSED, SITTING, moscow
from sit_tracker.journal import (
    CurrentPeriod,
    DayRecords,
    DayTotals,
    FinishedPeriod,
    WellbeingAnswer,
)
from sit_tracker.presence import Reason
from sit_tracker.ui.journal_window import JournalWindow
from ui_common import button, click, table_rows, visible_texts

pytestmark = pytest.mark.usefixtures("qapp")


def make_records(*periods: FinishedPeriod | CurrentPeriod) -> DayRecords:
    """Записи дня, итог которого тесту не важен."""
    return DayRecords(list(periods), DayTotals(sat_s=0, stood=0), wellbeing=None)


def first_visible_row(window: JournalWindow) -> list[str]:
    """Верхняя из строк, которые видны при нынешней прокрутке."""
    return table_rows(window)[window.findChild(QTableWidget).rowAt(0)]


def selected_rows(window: JournalWindow) -> list[list[str]]:
    selected = window.findChild(QTableWidget).selectionModel().selectedRows()
    return [table_rows(window)[index.row()] for index in selected]


def test_periods_are_shown_in_words_from_newest_to_oldest() -> None:
    # arrange: порог 30 минут, к текущему сидению он уже 40; отсутствие тоже длиннее порога
    days = {
        date(2026, 12, 28): make_records(
            FinishedPeriod(SITTING, moscow(28, 10, 0), moscow(28, 11, 15), Reason.LEFT, 30 * 60),
            FinishedPeriod(AWAY, moscow(28, 11, 15), moscow(28, 11, 55), Reason.RETURNED, 30 * 60),
            FinishedPeriod(SITTING, moscow(28, 11, 55), moscow(28, 12, 20), Reason.PAUSE, 30 * 60),
            FinishedPeriod(PAUSED, moscow(28, 12, 20), moscow(28, 12, 50), Reason.RESUME, 40 * 60),
            CurrentPeriod(SITTING, moscow(28, 12, 50), now=moscow(28, 13, 31), limit_s=40 * 60),
        )
    }

    # act
    window = JournalWindow(days.__getitem__, lambda: date(2026, 12, 28), MOSCOW)

    # assert
    table = window.findChild(QTableWidget)
    assert [table.horizontalHeaderItem(column).text() for column in range(6)] == [
        "Вид",
        "Начало",
        "Конец",
        "Длительность",
        "Сверх порога",
        "Чем закончился",
    ]
    assert table_rows(window) == [
        ["Сидит", "12:50", "сейчас", "41 мин", "1 мин", ""],
        ["Пауза", "12:20", "12:50", "30 мин", "", "Пауза закончилась"],
        ["Сидит", "11:55", "12:20", "25 мин", "", "Началась пауза"],
        ["Отсутствует", "11:15", "11:55", "40 мин", "", "Вы вернулись"],
        ["Сидит", "10:00", "11:15", "1 ч 15 мин", "45 мин", "Вы отошли"],
    ]


def test_every_reason_of_period_end_is_shown_in_words() -> None:
    # arrange: по периоду на каждую причину, какие только бывают
    days = {
        date(2026, 12, 28): make_records(
            *(
                FinishedPeriod(SITTING, moscow(28, hour), moscow(28, hour, 10), reason, 30 * 60)
                for hour, reason in enumerate(Reason)
            )
        )
    }

    # act
    window = JournalWindow(days.__getitem__, lambda: date(2026, 12, 28), MOSCOW)

    # assert
    shown = [row[-1] for row in reversed(table_rows(window))]
    assert dict(zip(Reason, shown, strict=True)) == {
        Reason.LEFT: "Вы отошли",
        Reason.RETURNED: "Вы вернулись",
        Reason.RETURNED_CAMERA: "Камера увидела, что вы вернулись",
        Reason.SLEEP: "Компьютер спал",
        Reason.NO_INPUT: "Долго не было мыши и клавиатуры",
        Reason.CAMERA_FAULT: "Камера не работала",
        Reason.PAUSE: "Началась пауза",
        Reason.RESUME: "Пауза закончилась",
        Reason.QUIT: "Вы вышли из программы",
        Reason.CRASH: "Программа прервалась",
    }


def test_duration_and_excess_shorter_than_minute_are_not_shown_as_zero() -> None:
    # arrange: порог 30 минут; первое сидение кончилось ровно на нём, второе — на 20 секунд позже
    days = {
        date(2026, 12, 28): make_records(
            FinishedPeriod(SITTING, moscow(28, 9), moscow(28, 9, 30), Reason.PAUSE, 30 * 60),
            FinishedPeriod(
                PAUSED, moscow(28, 9, 30), moscow(28, 9, 30) + 40, Reason.RESUME, 30 * 60
            ),
            FinishedPeriod(SITTING, moscow(28, 10), moscow(28, 10, 30) + 20, Reason.LEFT, 30 * 60),
        )
    }

    # act
    window = JournalWindow(days.__getitem__, lambda: date(2026, 12, 28), MOSCOW)

    # assert: длительность и сколько сверх порога
    assert [(row[3], row[4]) for row in table_rows(window)] == [
        ("30 мин", "меньше минуты"),
        ("меньше минуты", ""),
        ("30 мин", ""),
    ]


def test_time_from_other_day_has_its_date() -> None:
    # arrange
    days = {
        date(2026, 12, 27): make_records(
            FinishedPeriod(SITTING, moscow(26, 23), moscow(27, 1), Reason.LEFT, 30 * 60),
            FinishedPeriod(AWAY, moscow(27, 1), moscow(27, 9), Reason.RETURNED, 30 * 60),
            FinishedPeriod(PAUSED, moscow(27, 22), moscow(28, 0), Reason.RESUME, 30 * 60),
        ),
        date(2026, 12, 28): make_records(),
    }
    window = JournalWindow(days.__getitem__, lambda: date(2026, 12, 28), MOSCOW)
    window.show()

    # act
    click(window, "Назад")

    # assert: полночь, которой кончился день, — это уже следующий день
    assert [(row[1], row[2]) for row in table_rows(window)] == [
        ("22:00", "28.12 00:00"),
        ("01:00", "09:00"),
        ("26.12 23:00", "01:00"),
    ]


def test_each_day_has_its_own_totals_and_wellbeing_answer() -> None:
    # arrange: на вечерний вопрос ответили только 27-го; итоги нарочно не сходятся с периодом:
    # окно не считает их само, а берёт из журнала
    period = FinishedPeriod(SITTING, moscow(27, 23), moscow(28, 1), Reason.LEFT, 30 * 60)
    days = {
        date(2026, 12, 27): DayRecords(
            [period],
            DayTotals(sat_s=15000, stood=6),
            WellbeingAnswer(date(2026, 12, 27), back=3, neck=5, head=10),
        ),
        date(2026, 12, 28): DayRecords([period], DayTotals(sat_s=3600, stood=1), wellbeing=None),
    }
    window = JournalWindow(days.__getitem__, lambda: date(2026, 12, 28), MOSCOW)
    window.show()

    # act
    click(window, "Назад")
    with_answer = visible_texts(window)
    click(window, "Вперёд")
    without_answer = visible_texts(window)

    # assert
    assert with_answer == [
        "Воскресенье, 27 декабря 2026",
        "Сидели 4 ч 10 мин, вставали 6 раз",
        "Боль от 0 до 10: спина 3, шея 5, голова 10",
    ]
    assert without_answer == [
        "Понедельник, 28 декабря 2026",
        "Сидели 1 ч 0 мин, вставали 1 раз",
    ]


def test_days_turn_one_by_one_but_not_further_than_today() -> None:
    # arrange
    days = {
        date(2026, 12, 26): make_records(),
        date(2026, 12, 27): make_records(),
        date(2026, 12, 28): make_records(),
    }
    window = JournalWindow(days.__getitem__, lambda: date(2026, 12, 28), MOSCOW)
    window.show()
    shown = [(visible_texts(window)[0], button(window, "Вперёд").isEnabled())]

    # act
    for turn in ("Назад", "Назад", "Вперёд", "Вперёд"):
        click(window, turn)
        shown.append((visible_texts(window)[0], button(window, "Вперёд").isEnabled()))

    # assert: день в окне и можно ли листать дальше
    assert shown == [
        ("Понедельник, 28 декабря 2026", False),
        ("Воскресенье, 27 декабря 2026", True),
        ("Суббота, 26 декабря 2026", True),
        ("Воскресенье, 27 декабря 2026", True),
        ("Понедельник, 28 декабря 2026", False),
    ]


def test_button_today_returns_from_past_day_at_once() -> None:
    # arrange
    days = {
        date(2026, 12, 26): make_records(),
        date(2026, 12, 27): make_records(),
        date(2026, 12, 28): make_records(),
    }
    window = JournalWindow(days.__getitem__, lambda: date(2026, 12, 28), MOSCOW)
    window.show()
    click(window, "Назад")
    click(window, "Назад")

    # act
    click(window, "Сегодня")

    # assert
    assert visible_texts(window)[0] == "Понедельник, 28 декабря 2026"


def test_day_without_records_is_said_in_words_until_other_day_is_opened() -> None:
    # arrange
    days = {
        date(2026, 12, 27): DayRecords([], DayTotals(sat_s=0, stood=0), wellbeing=None),
        date(2026, 12, 28): DayRecords(
            [FinishedPeriod(SITTING, moscow(28, 9), moscow(28, 9, 20), Reason.LEFT, 30 * 60)],
            DayTotals(sat_s=1200, stood=1),
            wellbeing=None,
        ),
    }
    window = JournalWindow(days.__getitem__, lambda: date(2026, 12, 28), MOSCOW)
    window.show()

    # act
    click(window, "Назад")
    empty_day = (visible_texts(window), table_rows(window))
    click(window, "Вперёд")
    other_day = (visible_texts(window), table_rows(window))

    # assert
    assert empty_day == (["Воскресенье, 27 декабря 2026", "Записей за этот день нет"], [])
    assert other_day == (
        ["Понедельник, 28 декабря 2026", "Сидели 20 мин, вставали 1 раз"],
        [["Сидит", "09:00", "09:20", "20 мин", "", "Вы отошли"]],
    )


def test_new_period_keeps_scrolled_rows_and_selected_period_in_place() -> None:
    # arrange: 60 пауз по 10 минут и текущее сидение; окно прокручено до самых старых, выделена
    # пауза с 00:20
    pauses = [
        FinishedPeriod(
            PAUSED, moscow(28, 0) + 600 * i, moscow(28, 0) + 600 * (i + 1), Reason.RESUME, 30 * 60
        )
        for i in range(60)
    ]
    days = {
        date(2026, 12, 28): make_records(
            *pauses, CurrentPeriod(SITTING, moscow(28, 10), now=moscow(28, 10, 20), limit_s=30 * 60)
        )
    }
    window = JournalWindow(days.__getitem__, lambda: date(2026, 12, 28), MOSCOW)
    window.show()
    table = window.findChild(QTableWidget)
    table.selectRow(58)
    table.verticalScrollBar().setValue(table.verticalScrollBar().maximum())
    before = (first_visible_row(window), selected_rows(window))

    # act: сидение кончилось, началось отсутствие
    days[date(2026, 12, 28)] = make_records(
        *pauses,
        FinishedPeriod(SITTING, moscow(28, 10), moscow(28, 10, 21), Reason.LEFT, 30 * 60),
        CurrentPeriod(AWAY, moscow(28, 10, 21), now=moscow(28, 10, 25), limit_s=30 * 60),
    )
    window.refresh()

    # assert
    assert before[1] == [["Пауза", "00:20", "00:30", "10 мин", "", "Пауза закончилась"]]
    assert (first_visible_row(window), selected_rows(window)) == before
    assert table_rows(window)[:3] == [
        ["Отсутствует", "10:21", "сейчас", "4 мин", "", ""],
        ["Сидит", "10:00", "10:21", "21 мин", "", "Вы отошли"],
        ["Пауза", "09:50", "10:00", "10 мин", "", "Пауза закончилась"],
    ]


def test_new_period_is_seen_at_once_when_table_is_not_scrolled() -> None:
    # arrange: 60 пауз по 10 минут, видны самые новые
    pauses = [
        FinishedPeriod(
            PAUSED, moscow(28, 0) + 600 * i, moscow(28, 0) + 600 * (i + 1), Reason.RESUME, 30 * 60
        )
        for i in range(60)
    ]
    days = {date(2026, 12, 28): make_records(*pauses)}
    window = JournalWindow(days.__getitem__, lambda: date(2026, 12, 28), MOSCOW)
    window.show()

    # act
    days[date(2026, 12, 28)] = make_records(
        *pauses, CurrentPeriod(SITTING, moscow(28, 10), now=moscow(28, 10, 20), limit_s=30 * 60)
    )
    window.refresh()

    # assert
    assert first_visible_row(window) == ["Сидит", "10:00", "сейчас", "20 мин", "", ""]


def test_other_day_opened_from_scrolled_table_starts_with_its_newest_period() -> None:
    # arrange: в обоих днях по 60 пауз по 10 минут; сегодняшний день прокручен до самых старых
    days = {
        date(2026, 12, day): make_records(
            *(
                FinishedPeriod(
                    PAUSED,
                    moscow(day, 0) + 600 * i,
                    moscow(day, 0) + 600 * (i + 1),
                    Reason.RESUME,
                    30 * 60,
                )
                for i in range(60)
            )
        )
        for day in (27, 28)
    }
    window = JournalWindow(days.__getitem__, lambda: date(2026, 12, 28), MOSCOW)
    window.show()
    scroll_bar = window.findChild(QTableWidget).verticalScrollBar()
    scroll_bar.setValue(scroll_bar.maximum())

    # act
    click(window, "Назад")

    # assert
    assert visible_texts(window)[0] == "Воскресенье, 27 декабря 2026"
    assert first_visible_row(window)[1] == "09:50"
    assert len(table_rows(window)) == 60


def test_period_removed_from_journal_disappears_from_open_window() -> None:
    # arrange: в 10:15 камера ошибочно увидела вернувшегося человека
    sitting = FinishedPeriod(SITTING, moscow(28, 9, 40), moscow(28, 10), Reason.LEFT, 30 * 60)
    days = {
        date(2026, 12, 28): make_records(
            sitting,
            FinishedPeriod(
                AWAY, moscow(28, 10), moscow(28, 10, 15), Reason.RETURNED_CAMERA, 30 * 60
            ),
            CurrentPeriod(SITTING, moscow(28, 10, 15), now=moscow(28, 10, 16), limit_s=30 * 60),
        )
    }
    window = JournalWindow(days.__getitem__, lambda: date(2026, 12, 28), MOSCOW)

    # act: возвращения не было, и журнал продолжил прежнее отсутствие
    days[date(2026, 12, 28)] = make_records(
        sitting, CurrentPeriod(AWAY, moscow(28, 10), now=moscow(28, 10, 20), limit_s=30 * 60)
    )
    window.refresh()

    # assert
    assert table_rows(window) == [
        ["Отсутствует", "10:00", "сейчас", "20 мин", "", ""],
        ["Сидит", "09:40", "10:00", "20 мин", "", "Вы отошли"],
    ]


def test_window_opened_on_today_goes_to_new_day_after_midnight() -> None:
    # arrange
    today = Mock(return_value=date(2026, 12, 28))
    days = {date(2026, 12, 28): make_records(), date(2026, 12, 29): make_records()}
    window = JournalWindow(days.__getitem__, today, MOSCOW)
    window.show()

    # act
    today.return_value = date(2026, 12, 29)
    window.refresh()

    # assert
    assert visible_texts(window)[0] == "Вторник, 29 декабря 2026"
    assert button(window, "Вперёд").isEnabled() is False


def test_window_turned_to_past_day_stays_there_after_midnight() -> None:
    # arrange
    today = Mock(return_value=date(2026, 12, 28))
    days = {date(2026, 12, 27): make_records(), date(2026, 12, 28): make_records()}
    window = JournalWindow(days.__getitem__, today, MOSCOW)
    window.show()
    click(window, "Назад")

    # act
    today.return_value = date(2026, 12, 29)
    window.refresh()

    # assert
    assert visible_texts(window)[0] == "Воскресенье, 27 декабря 2026"


def test_shown_records_stay_with_explanation_while_journal_is_unreadable() -> None:
    # arrange
    sitting = FinishedPeriod(SITTING, moscow(28, 9), moscow(28, 9, 20), Reason.LEFT, 30 * 60)
    away = CurrentPeriod(AWAY, moscow(28, 9, 20), now=moscow(28, 9, 30), limit_s=30 * 60)
    days = {
        date(2026, 12, 28): DayRecords([sitting], DayTotals(sat_s=1200, stood=0), wellbeing=None)
    }
    window = JournalWindow(days.__getitem__, lambda: date(2026, 12, 28), MOSCOW)
    window.show()

    # act
    days[date(2026, 12, 28)] = None
    window.refresh()
    unreadable = (visible_texts(window), table_rows(window))
    days[date(2026, 12, 28)] = DayRecords(
        [sitting, away], DayTotals(sat_s=1200, stood=1), wellbeing=None
    )
    window.refresh()
    readable = (visible_texts(window), table_rows(window))

    # assert
    assert unreadable == (
        [
            "Понедельник, 28 декабря 2026",
            "Сидели 20 мин, вставали 0 раз",
            "Журнал сейчас не читается, новых записей здесь пока нет",
        ],
        [["Сидит", "09:00", "09:20", "20 мин", "", "Вы отошли"]],
    )
    assert readable == (
        ["Понедельник, 28 декабря 2026", "Сидели 20 мин, вставали 1 раз"],
        [
            ["Отсутствует", "09:20", "сейчас", "10 мин", "", ""],
            ["Сидит", "09:00", "09:20", "20 мин", "", "Вы отошли"],
        ],
    )


def test_day_that_cannot_be_read_does_not_replace_shown_one() -> None:
    # arrange
    days = {
        date(2026, 12, 27): None,
        date(2026, 12, 28): DayRecords(
            [FinishedPeriod(SITTING, moscow(28, 9), moscow(28, 9, 20), Reason.LEFT, 30 * 60)],
            DayTotals(sat_s=1200, stood=1),
            wellbeing=None,
        ),
    }
    window = JournalWindow(days.__getitem__, lambda: date(2026, 12, 28), MOSCOW)
    window.show()

    # act
    click(window, "Назад")

    # assert: записи 28-го не подписаны чужой датой
    assert visible_texts(window) == [
        "Понедельник, 28 декабря 2026",
        "Сидели 20 мин, вставали 1 раз",
        "Журнал сейчас не читается, новых записей здесь пока нет",
    ]
    assert table_rows(window) == [["Сидит", "09:00", "09:20", "20 мин", "", "Вы отошли"]]


def test_window_opened_while_journal_is_unreadable_says_so_and_fills_later() -> None:
    # arrange
    days = {date(2026, 12, 28): None}
    window = JournalWindow(days.__getitem__, lambda: date(2026, 12, 28), MOSCOW)
    window.show()
    unreadable = visible_texts(window)

    # act
    days[date(2026, 12, 28)] = DayRecords(
        [CurrentPeriod(SITTING, moscow(28, 9), now=moscow(28, 9, 20), limit_s=30 * 60)],
        DayTotals(sat_s=1200, stood=0),
        wellbeing=None,
    )
    window.refresh()

    # assert
    assert unreadable == [
        "Понедельник, 28 декабря 2026",
        "Журнал сейчас не читается, новых записей здесь пока нет",
    ]
    assert visible_texts(window) == [
        "Понедельник, 28 декабря 2026",
        "Сидели 20 мин, вставали 0 раз",
    ]
    assert table_rows(window) == [["Сидит", "09:00", "сейчас", "20 мин", "", ""]]
