"""Тексты интерфейса и вид иконки."""

import pytest

from common import AWAY, MOSCOW, PAUSED, SITTING, moscow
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
    state_text,
    today_text,
)
from ui_common import make_status


@pytest.mark.parametrize(
    ("minutes", "color"),
    [
        pytest.param(20, GREEN, id="below_70_percent"),
        pytest.param(21, YELLOW, id="exactly_70_percent"),
        pytest.param(30, RED, id="exactly_limit"),
        pytest.param(45, RED, id="over_limit"),
    ],
)
def test_icon_shows_minutes_of_sitting_and_its_color_shows_how_close_limit_is(
    minutes: int, color: str
) -> None:
    # arrange
    status = make_status(state=SITTING, minutes=minutes, limit_min=30, fault=False)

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
    status = make_status(state=state, minutes=0, fault=False)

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
    ("minutes", "limit_min", "color", "text"),
    [
        pytest.param(29, 30, YELLOW, "Сидите без перерыва: 29 мин из 30", id="before_limit"),
        pytest.param(
            30, 30, RED, "Сидите без перерыва: 30 мин, пора встать (порог 30)", id="at_limit"
        ),
        pytest.param(
            2, 2.5, YELLOW, "Сидите без перерыва: 2 мин из 2,5", id="before_fractional_limit"
        ),
        pytest.param(
            3,
            2.5,
            RED,
            "Сидите без перерыва: 3 мин, пора встать (порог 2,5)",
            id="after_fractional_limit",
        ),
    ],
)
def test_state_text_calls_to_stand_up_exactly_when_icon_is_red(
    minutes: int, limit_min: float, color: str, text: str
) -> None:
    # arrange
    status = make_status(state=SITTING, minutes=minutes, limit_min=limit_min)

    # act
    shown = (icon_spec(status).color, state_text(status, MOSCOW))

    # assert
    assert shown == (color, text)


@pytest.mark.parametrize(
    ("state", "paused_until", "text"),
    [
        pytest.param(AWAY, None, "Вы отошли", id="away"),
        pytest.param(PAUSED, moscow(28, 19, 30), "Пауза до 19:30", id="pause_with_end"),
        pytest.param(PAUSED, None, "Пауза до включения", id="pause_until_resumed"),
    ],
)
def test_state_text_explains_absence_and_pause(
    state: State, paused_until: float | None, text: str
) -> None:
    # arrange
    status = make_status(state=state, paused_until=paused_until)

    # act
    shown = state_text(status, MOSCOW)

    # assert
    assert shown == text


@pytest.mark.parametrize(
    ("seconds", "stood", "text"),
    [
        pytest.param(15000, 6, "Сегодня: 4 ч 10 мин, вставали 6 раз", id="hours_and_minutes"),
        pytest.param(300, 2, "Сегодня: 5 мин, вставали 2 раза", id="only_minutes"),
        pytest.param(3599.9, 0, "Сегодня: 59 мин, вставали 0 раз", id="unfinished_minute"),
        pytest.param(3600, 1, "Сегодня: 1 ч 0 мин, вставали 1 раз", id="exactly_hour"),
    ],
)
def test_today_text_has_full_hours_and_minutes_and_right_word_form_after_number(
    seconds: float, stood: int, text: str
) -> None:
    # act
    shown = today_text(seconds, stood)

    # assert
    assert shown == text


@pytest.mark.parametrize(
    ("minutes", "text"),
    [
        pytest.param(40, "Вы сидите 40 минут. Встаньте", id="many"),
        pytest.param(31, "Вы сидите 31 минуту. Встаньте", id="ends_with_1"),
        pytest.param(32, "Вы сидите 32 минуты. Встаньте", id="ends_with_2"),
        pytest.param(111, "Вы сидите 111 минут. Встаньте", id="ends_with_11"),
    ],
)
def test_reminder_text_has_right_word_form_after_number(minutes: int, text: str) -> None:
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
