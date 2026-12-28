"""Тексты интерфейса и вид иконки."""

import pytest

from common import AWAY, PAUSED, SITTING
from sit_tracker.presence import State
from sit_tracker.ui.texts import (
    GRAY,
    GREEN,
    RED,
    YELLOW,
    IconSpec,
    icon_spec,
    reminder_text,
    snooze_text,
    today_text,
)
from ui_common import make_status


@pytest.mark.parametrize(
    ("minutes", "color"),
    [
        pytest.param(20, GREEN, id="below_70_percent"),
        pytest.param(21, YELLOW, id="exactly_70_percent"),
        pytest.param(30, RED, id="exactly_limit"),
    ],
)
def test_icon_shows_minutes_of_sitting_and_its_color_shows_how_close_limit_is(
    minutes: int, color: str
) -> None:
    # arrange
    status = make_status(state=SITTING, minutes=minutes, limit_min=30)

    # act
    spec = icon_spec(status)

    # assert
    assert spec == IconSpec(text=str(minutes), color=color, badge=False)


@pytest.mark.parametrize(
    ("state", "text"),
    [pytest.param(AWAY, "–", id="away"), pytest.param(PAUSED, "II", id="paused")],
)
def test_icon_is_gray_sign_when_user_is_not_sitting(state: State, text: str) -> None:
    # arrange
    status = make_status(state=state, minutes=0)

    # act
    spec = icon_spec(status)

    # assert
    assert spec == IconSpec(text=text, color=GRAY, badge=False)


@pytest.mark.parametrize("state", [SITTING, AWAY, PAUSED])
def test_icon_has_fault_badge_in_every_state(state: State) -> None:
    # arrange
    status = make_status(state=state, fault=True)

    # act
    spec = icon_spec(status)

    # assert
    assert spec.badge is True


@pytest.mark.parametrize(
    ("seconds", "stood", "text"),
    [
        pytest.param(15000, 6, "Сегодня: 4 ч 10 мин, вставали 6 раз", id="hours_and_minutes"),
        pytest.param(300, 2, "Сегодня: 5 мин, вставали 2 раза", id="only_minutes"),
        pytest.param(3599.9, 0, "Сегодня: 59 мин, вставали 0 раз", id="unfinished_minute"),
        pytest.param(3600, 1, "Сегодня: 1 ч 0 мин, вставали 1 раз", id="exactly_hour"),
        pytest.param(3600, 12, "Сегодня: 1 ч 0 мин, вставали 12 раз", id="stood_12_times"),
        pytest.param(3600, 22, "Сегодня: 1 ч 0 мин, вставали 22 раза", id="stood_22_times"),
    ],
)
def test_today_text_has_full_hours_and_minutes_and_agrees_with_number(
    seconds: float, stood: int, text: str
) -> None:
    # act
    shown = today_text(seconds, stood)

    # assert
    assert shown == text


@pytest.mark.parametrize(
    ("minutes", "text"),
    [
        pytest.param(40, "Вы сидите 40 минут. Встаньте", id="40"),
        pytest.param(31, "Вы сидите 31 минуту. Встаньте", id="31"),
        pytest.param(32, "Вы сидите 32 минуты. Встаньте", id="32"),
        pytest.param(111, "Вы сидите 111 минут. Встаньте", id="111"),
    ],
)
def test_reminder_text_agrees_with_number(minutes: int, text: str) -> None:
    # act
    shown = reminder_text(minutes)

    # assert
    assert shown == text


@pytest.mark.parametrize(
    ("minutes", "text"),
    [
        pytest.param(5.0, "Ещё 5 минут", id="whole_number_without_fraction"),
        pytest.param(2.5, "Ещё 2,5 минуты", id="fraction"),
    ],
)
def test_snooze_text_shows_whole_and_fractional_minutes(minutes: float, text: str) -> None:
    # act
    shown = snooze_text(minutes)

    # assert
    assert shown == text
