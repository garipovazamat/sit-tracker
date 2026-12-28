"""Иконка в трее: перерисовка, состав меню, отметка режима и сигналы пунктов."""

from typing import Any

import pytest
from PySide6.QtGui import QAction

from common import PAUSED, SITTING
from sit_tracker.presence import State
from sit_tracker.settings import Mode
from sit_tracker.ui.tray import Tray
from ui_common import make_status

pytestmark = pytest.mark.usefixtures("qapp")


def menu_item(tray: Tray, text: str) -> QAction:
    """Пункт меню или подменю с подписью text."""
    return {item.text(): item for item in tray.contextMenu().findChildren(QAction)}[text]


def menu_items(tray: Tray) -> list[tuple[str, bool]]:
    """Подписи пунктов меню по порядку и видны ли они."""
    return [(item.text(), item.isVisible()) for item in tray.contextMenu().actions()]


def record_signals(tray: Tray) -> list[tuple[Any, ...]]:
    """Список, в который попадают все сигналы меню: имя и значение, если оно есть."""
    signals: list[tuple[Any, ...]] = []
    tray.mode_chosen.connect(lambda mode: signals.append(("mode", mode)))
    tray.pause_chosen.connect(lambda minutes: signals.append(("pause", minutes)))
    tray.resume_chosen.connect(lambda: signals.append(("resume",)))
    tray.settings_clicked.connect(lambda: signals.append(("settings",)))
    tray.export_clicked.connect(lambda: signals.append(("export",)))
    tray.quit_clicked.connect(lambda: signals.append(("quit",)))
    return signals


def test_icon_is_redrawn_only_when_it_looks_different() -> None:
    # arrange
    tray = Tray()
    tray.show_status(make_status(minutes=20, limit_min=30, today_s=1200))
    first = tray.icon().cacheKey()

    # act
    tray.show_status(make_status(minutes=20, limit_min=30, today_s=1205))
    five_seconds_later = tray.icon().cacheKey()
    tray.show_status(make_status(minutes=21, limit_min=30, today_s=1260))
    minute_later = tray.icon().cacheKey()

    # assert
    assert five_seconds_later == first
    assert minute_later != first


def test_menu_offers_resume_instead_of_pause_only_while_paused() -> None:
    # arrange
    tray = Tray()

    # act
    tray.show_status(make_status(state=PAUSED, today_s=300, stood=2))
    while_paused = menu_items(tray)
    tray.show_status(make_status(state=SITTING, today_s=15000, stood=6))
    while_sitting = menu_items(tray)

    # assert
    assert while_paused == [
        ("Сегодня: 5 мин, вставали 2 раза", True),
        ("Режим:", True),
        ("Мягко", True),
        ("По нарастающей", True),
        ("Жёстко", True),
        ("Пауза", False),
        ("Продолжить", True),
        ("Настройки…", True),
        ("Выгрузить в CSV…", True),
        ("Выход", True),
    ]
    assert while_sitting == [
        ("Сегодня: 4 ч 10 мин, вставали 6 раз", True),
        ("Режим:", True),
        ("Мягко", True),
        ("По нарастающей", True),
        ("Жёстко", True),
        ("Пауза", True),
        ("Продолжить", False),
        ("Настройки…", True),
        ("Выгрузить в CSV…", True),
        ("Выход", True),
    ]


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
    ("state", "item", "signal"),
    [
        pytest.param(SITTING, "Мягко", ("mode", Mode.SOFT), id="soft"),
        pytest.param(SITTING, "По нарастающей", ("mode", Mode.ESCALATING), id="escalating"),
        pytest.param(SITTING, "Жёстко", ("mode", Mode.HARD), id="hard"),
        pytest.param(SITTING, "30 минут", ("pause", 30), id="half_hour"),
        pytest.param(SITTING, "1 час", ("pause", 60), id="hour"),
        pytest.param(SITTING, "До включения", ("pause", None), id="until_resumed"),
        pytest.param(PAUSED, "Продолжить", ("resume",), id="resume"),
        pytest.param(SITTING, "Настройки…", ("settings",), id="settings"),
        pytest.param(SITTING, "Выгрузить в CSV…", ("export",), id="export"),
        pytest.param(SITTING, "Выход", ("quit",), id="quit"),
    ],
)
def test_menu_item_gives_its_own_signal(state: State, item: str, signal: tuple[Any, ...]) -> None:
    # arrange
    tray = Tray()
    tray.show_status(make_status(state=state))
    signals = record_signals(tray)

    # act
    menu_item(tray, item).trigger()

    # assert
    assert signals == [signal]
