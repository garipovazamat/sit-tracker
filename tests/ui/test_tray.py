"""Иконка в трее: перерисовка, состав меню, отметка режима и сигналы пунктов."""

from typing import Any

import pytest
from PySide6.QtGui import QAction

from common import AWAY, PAUSED, SITTING
from sit_tracker.presence import State
from sit_tracker.settings import Mode
from sit_tracker.ui.tray import Tray
from ui_common import make_status

pytestmark = pytest.mark.usefixtures("qapp")


def menu_item(tray: Tray, text: str) -> QAction:
    """Пункт меню или подменю с подписью text."""
    return {item.text(): item for item in tray.contextMenu().findChildren(QAction)}[text]


def record_signals(tray: Tray) -> list[tuple[Any, ...]]:
    """Список, в который попадают все сигналы меню: имя и значение, если оно есть."""
    signals: list[tuple[Any, ...]] = []
    tray.mode_chosen.connect(lambda mode: signals.append(("mode", mode)))
    tray.pause_chosen.connect(lambda minutes: signals.append(("pause", minutes)))
    tray.resume_chosen.connect(lambda: signals.append(("resume",)))
    tray.wellbeing_clicked.connect(lambda: signals.append(("wellbeing",)))
    tray.settings_clicked.connect(lambda: signals.append(("settings",)))
    tray.journal_clicked.connect(lambda: signals.append(("journal",)))
    tray.export_clicked.connect(lambda: signals.append(("export",)))
    tray.quit_clicked.connect(lambda: signals.append(("quit",)))
    return signals


def test_icon_is_not_redrawn_while_it_looks_the_same() -> None:
    # arrange
    tray = Tray()
    tray.show_status(make_status(state=SITTING, minutes=10, limit_min=30, today_s=600))
    before = tray.icon().cacheKey()

    # act
    tray.show_status(make_status(state=SITTING, minutes=10, limit_min=30, today_s=605))

    # assert
    assert tray.icon().cacheKey() == before


@pytest.mark.parametrize(
    ("minutes", "limit_min", "fault"),
    [
        pytest.param(11, 30, False, id="number"),
        # Порог достигнут: число то же, но иконка из зелёной стала красной.
        pytest.param(10, 10, False, id="color"),
        pytest.param(10, 30, True, id="fault_badge"),
    ],
)
def test_icon_is_redrawn_when_its_number_or_color_or_fault_badge_changes(
    minutes: int, limit_min: float, fault: bool
) -> None:
    # arrange: зелёное число 10 без знака неисправности
    tray = Tray()
    tray.show_status(make_status(state=SITTING, minutes=10, limit_min=30, fault=False))
    before = tray.icon().cacheKey()

    # act
    tray.show_status(make_status(state=SITTING, minutes=minutes, limit_min=limit_min, fault=fault))

    # assert
    assert tray.icon().cacheKey() != before


def test_menu_shows_state_and_totals_of_today_above_items() -> None:
    # arrange
    tray = Tray()
    tray.show_status(make_status(state=AWAY, today_s=300, stood=2))

    # act
    tray.show_status(make_status(state=SITTING, minutes=23, limit_min=30, today_s=15000, stood=6))

    # assert: actions() отдаёт и пункты, скрытые в этом состоянии
    assert [item.text() for item in tray.contextMenu().actions()] == [
        "Сидите без перерыва: 23 мин из 30",
        "Сегодня: 4 ч 10 мин, вставали 6 раз",
        "Режим:",
        "Мягко",
        "По нарастающей",
        "Жёстко",
        "Пауза",
        "Продолжить",
        "Как вы себя чувствуете?…",
        "Настройки…",
        "Журнал…",
        "Выгрузить в CSV…",
        "Выход",
    ]


@pytest.mark.parametrize(
    ("before", "now", "pause_offered", "resume_offered"),
    [
        pytest.param(SITTING, PAUSED, False, True, id="paused"),
        pytest.param(PAUSED, SITTING, True, False, id="sitting"),
        pytest.param(PAUSED, AWAY, True, False, id="away"),
    ],
)
def test_menu_offers_resume_while_paused_and_pause_in_other_states(
    before: State, now: State, pause_offered: bool, resume_offered: bool
) -> None:
    # arrange
    tray = Tray()
    tray.show_status(make_status(state=before))

    # act
    tray.show_status(make_status(state=now))

    # assert
    assert menu_item(tray, "Пауза").isVisible() is pause_offered
    assert menu_item(tray, "Продолжить").isVisible() is resume_offered


def test_status_update_marks_current_mode_and_gives_no_signals() -> None:
    # arrange
    tray = Tray()
    signals = record_signals(tray)
    tray.show_status(make_status(mode=Mode.SOFT))

    # act
    tray.show_status(make_status(mode=Mode.ESCALATING))

    # assert
    assert {
        name: menu_item(tray, name).isChecked() for name in ("Мягко", "По нарастающей", "Жёстко")
    } == {"Мягко": False, "По нарастающей": True, "Жёстко": False}
    assert signals == []


@pytest.mark.parametrize(
    ("current", "item", "chosen"),
    [
        pytest.param(Mode.HARD, "Мягко", Mode.SOFT, id="soft"),
        pytest.param(Mode.SOFT, "По нарастающей", Mode.ESCALATING, id="escalating"),
        pytest.param(Mode.SOFT, "Жёстко", Mode.HARD, id="hard"),
    ],
)
def test_clicked_mode_is_signalled(current: Mode, item: str, chosen: Mode) -> None:
    # arrange
    tray = Tray()
    tray.show_status(make_status(mode=current))
    signals = record_signals(tray)

    # act
    menu_item(tray, item).trigger()

    # assert
    assert signals == [("mode", chosen)]


@pytest.mark.parametrize(
    ("state", "item", "signal"),
    [
        pytest.param(SITTING, "30 минут", ("pause", 30), id="half_hour"),
        pytest.param(SITTING, "1 час", ("pause", 60), id="hour"),
        pytest.param(SITTING, "До включения", ("pause", None), id="until_resumed"),
        pytest.param(PAUSED, "Продолжить", ("resume",), id="resume"),
        pytest.param(SITTING, "Как вы себя чувствуете?…", ("wellbeing",), id="wellbeing"),
        pytest.param(SITTING, "Настройки…", ("settings",), id="settings"),
        pytest.param(SITTING, "Журнал…", ("journal",), id="journal"),
        pytest.param(SITTING, "Выгрузить в CSV…", ("export",), id="export"),
        pytest.param(SITTING, "Выход", ("quit",), id="quit"),
    ],
)
def test_menu_item_gives_its_own_signal(state: State, item: str, signal: tuple[Any, ...]) -> None:
    # arrange: вечерний вопрос ждёт ответа, и его пункт тоже виден
    tray = Tray()
    tray.show_status(make_status(state=state, wellbeing_unanswered=True))
    signals = record_signals(tray)

    # act
    menu_item(tray, item).trigger()

    # assert
    assert signals == [signal]
