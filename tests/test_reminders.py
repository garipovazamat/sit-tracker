"""Предупреждения о долгом сидении и вечерний вопрос."""

from datetime import date, datetime, time

import pytest

from common import MOSCOW
from sit_tracker.reminders import Level, ReminderPolicy, evening_due
from sit_tracker.settings import Mode, Settings

NOTIFY, SOUND, WINDOW, FULLSCREEN = Level.NOTIFY, Level.SOUND, Level.WINDOW, Level.FULLSCREEN


def ask_every_5_seconds(policy: ReminderPolicy, until: int) -> dict[int, Level | None]:
    """Ответы due на каждом опросе от 0 до until секунд сидения."""
    return {sat: policy.due(sat) for sat in range(0, until + 1, 5)}


def reminders_only_at(levels: dict[int, Level], until: int) -> dict[int, Level | None]:
    """Ожидаемые ответы due: levels в их моменты, None на остальных опросах до until."""
    return dict.fromkeys(range(0, until + 1, 5)) | levels


@pytest.mark.parametrize(
    ("mode", "sound_enabled", "levels"),
    [
        pytest.param(
            Mode.SOFT,
            True,
            {30 * 60: SOUND, 35 * 60: SOUND, 40 * 60: SOUND, 45 * 60: SOUND},
            id="soft",
        ),
        pytest.param(
            Mode.SOFT,
            False,
            {30 * 60: NOTIFY, 35 * 60: NOTIFY, 40 * 60: NOTIFY, 45 * 60: NOTIFY},
            id="soft_without_sound",
        ),
        pytest.param(
            Mode.ESCALATING,
            True,
            {30 * 60: NOTIFY, 35 * 60: SOUND, 40 * 60: WINDOW, 45 * 60: WINDOW},
            id="escalating",
        ),
        pytest.param(
            Mode.ESCALATING,
            False,
            {30 * 60: NOTIFY, 35 * 60: NOTIFY, 40 * 60: WINDOW, 45 * 60: WINDOW},
            id="escalating_without_sound",
        ),
        pytest.param(
            Mode.HARD,
            True,
            {30 * 60: FULLSCREEN, 35 * 60: FULLSCREEN, 40 * 60: FULLSCREEN, 45 * 60: FULLSCREEN},
            id="hard",
        ),
    ],
)
def test_reminders_at_limit_then_every_repeat_by_mode_and_sound_setting(
    mode: Mode, sound_enabled: bool, levels: dict[int, Level]
) -> None:
    # arrange
    policy = ReminderPolicy(
        Settings(limit_min=30, repeat_min=5, mode=mode, sound_enabled=sound_enabled)
    )

    # act
    answers = ask_every_5_seconds(policy, until=45 * 60)

    # assert
    assert answers == reminders_only_at(levels, until=45 * 60)


def test_next_reminder_comes_repeat_interval_after_moment_of_snoozing() -> None:
    # arrange: due засчитывает наступившее предупреждение выданным
    policy = ReminderPolicy(Settings(limit_min=30, repeat_min=5, mode=Mode.HARD))
    policy.due(1800)

    # act
    policy.snooze(1980)
    answers = [policy.due(2275), policy.due(2280)]

    # assert
    assert answers == [None, FULLSCREEN]


def test_new_mode_counts_reminders_already_given_in_previous_one() -> None:
    # arrange: два уведомления в «Мягко»; третье по нарастающей — окно
    policy = ReminderPolicy(Settings(limit_min=30, repeat_min=5, mode=Mode.SOFT))
    policy.due(1800)
    policy.due(2100)

    # act
    policy.update(Settings(limit_min=30, repeat_min=5, mode=Mode.ESCALATING), sat=2150)
    answer = policy.due(2400)

    # assert
    assert answer is WINDOW


def test_raising_limit_above_sitting_time_starts_reminders_over() -> None:
    # arrange: due засчитывает наступившее предупреждение выданным; второе было бы со звуком
    policy = ReminderPolicy(
        Settings(limit_min=30, repeat_min=5, mode=Mode.ESCALATING, sound_enabled=True)
    )
    policy.due(1800)

    # act
    policy.update(
        Settings(limit_min=60, repeat_min=5, mode=Mode.ESCALATING, sound_enabled=True), sat=2000
    )
    answers = [policy.due(2100), policy.due(3600)]

    # assert
    assert answers == [None, NOTIFY]


def test_lowering_limit_below_sitting_time_reminds_now() -> None:
    # arrange
    policy = ReminderPolicy(
        Settings(limit_min=30, repeat_min=5, mode=Mode.SOFT, sound_enabled=True)
    )

    # act
    policy.update(Settings(limit_min=10, repeat_min=5, mode=Mode.SOFT, sound_enabled=True), sat=900)
    answer = policy.due(900)

    # assert
    assert answer is SOUND


def test_new_repeat_interval_applies_to_pending_reminder() -> None:
    # arrange: due засчитывает наступившее предупреждение выданным
    policy = ReminderPolicy(
        Settings(limit_min=30, repeat_min=5, mode=Mode.SOFT, sound_enabled=True)
    )
    policy.due(1800)

    # act
    policy.update(
        Settings(limit_min=30, repeat_min=10, mode=Mode.SOFT, sound_enabled=True), sat=1900
    )
    answers = [policy.due(2100), policy.due(2400)]

    # assert
    assert answers == [None, SOUND]


def test_reset_starts_reminders_over() -> None:
    # arrange: due засчитывает наступившие уведомление и уведомление со звуком выданными
    policy = ReminderPolicy(
        Settings(limit_min=30, repeat_min=5, mode=Mode.ESCALATING, sound_enabled=True)
    )
    policy.due(1800)
    policy.due(2100)

    # act: после сброса первое предупреждение снова ровно на пороге, не раньше
    policy.reset()
    answers = [policy.due(1795), policy.due(1800)]

    # assert
    assert answers == [None, NOTIFY]


@pytest.mark.parametrize(
    ("evening_time", "now", "sitting", "last_asked", "expected"),
    [
        pytest.param("18:30", time(18, 29), True, date(2026, 12, 25), False, id="before_time"),
        pytest.param("18:30", time(18, 30), True, date(2026, 12, 25), True, id="at_time"),
        pytest.param(
            "21:00", time(20, 0), True, date(2026, 12, 25), False, id="before_custom_time"
        ),
        pytest.param("18:30", time(19, 0), False, date(2026, 12, 25), False, id="not_sitting"),
        pytest.param("18:30", time(19, 0), True, date(2026, 12, 26), False, id="asked_today"),
        pytest.param("18:30", time(19, 0), True, None, True, id="never_asked"),
    ],
)
def test_evening_question_is_due_once_a_day_after_set_time_while_user_sits(
    evening_time: str, now: time, sitting: bool, last_asked: date | None, expected: bool
) -> None:
    # arrange
    settings = Settings(evening_enabled=True, evening_time=evening_time)
    now_local = datetime.combine(date(2026, 12, 26), now, MOSCOW)

    # act
    due = evening_due(settings, now_local, sitting, last_asked)

    # assert
    assert due is expected


def test_disabled_evening_question_is_never_due() -> None:
    # arrange
    settings = Settings(evening_enabled=False, evening_time="18:30")
    now_local = datetime(2026, 12, 26, 19, 0, tzinfo=MOSCOW)

    # act
    due = evening_due(settings, now_local, sitting=True, last_asked=date(2026, 12, 25))

    # assert
    assert due is False
