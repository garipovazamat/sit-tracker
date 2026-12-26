"""Присутствие: смены состояния и их время при опросе каждые 5 секунд.

Трекер создаётся в момент 0; время в секундах от этого момента.
"""

from bisect import bisect_right
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

import pytest

from sit_tracker.presence import Check, PresenceTracker, State, Transition
from sit_tracker.settings import Settings

PERSON, EMPTY, BUSY, UNAVAILABLE = Check.PERSON, Check.EMPTY, Check.BUSY, Check.UNAVAILABLE
SITTING, AWAY, PAUSED = State.SITTING, State.AWAY, State.PAUSED
EXACT_IDLE: Mapping[int, float] = MappingProxyType({})


@dataclass(frozen=True)
class Run:
    """Что трекер выдал за прогон."""

    transitions: list[Transition]
    camera_wanted: dict[int, bool]
    """Ответ wants_camera на каждом опросе."""


def simulate(
    tracker: PresenceTracker,
    until: int,
    inputs: Iterable[int],
    checks: Mapping[int, Check],
    idle_errors: Mapping[int, float] = EXACT_IDLE,
) -> Run:
    """Опрашивает трекер каждые 5 с, начиная с 5 и до until включительно.

    inputs — моменты ввода, начиная с 0; checks — ответы камеры по моментам опросов:
    ответ приходит сразу после опроса; idle_errors — ошибка времени без ввода по моментам опросов.
    """
    moments = sorted(inputs)
    transitions: list[Transition] = []
    camera_wanted: dict[int, bool] = {}

    def poll(after: int, through: int) -> None:
        for now in range(after + 5, through + 1, 5):
            last_input = moments[bisect_right(moments, now) - 1]
            transitions.extend(tracker.tick(now, now - last_input + idle_errors.get(now, 0.0)))
            camera_wanted[now] = tracker.wants_camera(now)

    polled = 0
    for at, check in sorted(checks.items()):
        poll(polled, at)
        transitions.extend(tracker.camera_result(at, check, requested_at=at))
        polled = at
    poll(polled, until)
    return Run(transitions, camera_wanted)


def wanted_only_at(times: Iterable[int], until: int) -> dict[int, bool]:
    """Ожидаемые ответы wants_camera: да в моменты times, нет на остальных опросах до until."""
    return dict.fromkeys(range(5, until + 1, 5), False) | dict.fromkeys(times, True)


def test_leaving_is_backdated_to_last_input() -> None:
    # arrange
    tracker = PresenceTracker(Settings(camera_after_min=2, confirm_min=1), now=0)
    checks = {720: EMPTY, 740: EMPTY, 760: EMPTY, 780: EMPTY}

    # act
    run = simulate(tracker, until=780, inputs=range(0, 601, 30), checks=checks)

    # assert
    assert run.transitions == [Transition(600, "left", AWAY)]
    assert run.camera_wanted == wanted_only_at(checks, until=780)
    assert tracker.sitting_seconds(780) == 0


def test_idle_time_jitter_is_not_input() -> None:
    # arrange: время без ввода на опросах расходится с точным на десятки миллисекунд
    tracker = PresenceTracker(Settings(camera_after_min=2, confirm_min=1), now=0)
    checks = {120: EMPTY, 140: EMPTY, 160: EMPTY, 180: EMPTY}
    idle_errors = {125: -0.02, 130: 0.03, 135: -0.04, 150: -0.05, 155: 0.04, 165: -0.06}

    # act
    run = simulate(tracker, until=180, inputs=[0], checks=checks, idle_errors=idle_errors)

    # assert
    assert run.transitions == [Transition(0, "left", AWAY)]
    assert run.camera_wanted == wanted_only_at(checks, until=180)


def test_leaving_is_backdated_to_last_sighting() -> None:
    # arrange
    tracker = PresenceTracker(
        Settings(camera_after_min=2, camera_every_min=1, confirm_min=1), now=0
    )
    checks = {120: PERSON, 180: PERSON, 240: PERSON} | {
        300: EMPTY,
        320: EMPTY,
        340: EMPTY,
        360: EMPTY,
    }

    # act
    run = simulate(tracker, until=360, inputs=[0], checks=checks)

    # assert
    assert run.transitions == [Transition(240, "left", AWAY)]


def test_input_during_confirmation_cancels_leaving() -> None:
    # arrange
    tracker = PresenceTracker(Settings(camera_after_min=2, confirm_min=1), now=0)
    checks = {120: EMPTY, 140: EMPTY}

    # act
    run = simulate(tracker, until=200, inputs=[0, 149], checks=checks)

    # assert
    assert run.transitions == []
    assert run.camera_wanted == wanted_only_at(checks, until=200)
    assert tracker.sitting_seconds(200) == 200


def test_person_seen_during_confirmation_cancels_leaving() -> None:
    # arrange
    tracker = PresenceTracker(
        Settings(camera_after_min=2, camera_every_min=1, confirm_min=1), now=0
    )
    checks = {120: EMPTY, 140: PERSON, 200: PERSON}

    # act
    run = simulate(tracker, until=200, inputs=[0], checks=checks)

    # assert
    assert run.transitions == []
    assert run.camera_wanted == wanted_only_at(checks, until=200)


def test_return_by_input_starts_sitting_from_zero() -> None:
    # arrange
    tracker = PresenceTracker(
        Settings(camera_after_min=2, camera_every_min=1, confirm_min=1), now=0
    )
    checks = {120: EMPTY, 140: EMPTY, 160: EMPTY, 180: EMPTY} | dict.fromkeys(
        range(240, 541, 60), EMPTY
    )

    # act
    run = simulate(tracker, until=660, inputs=[0, 600], checks=checks)

    # assert
    assert run.transitions == [Transition(0, "left", AWAY), Transition(600, "returned", SITTING)]
    assert tracker.sitting_seconds(660) == 60


def test_person_seen_while_away_is_a_return() -> None:
    # arrange
    tracker = PresenceTracker(
        Settings(camera_after_min=2, camera_every_min=1, confirm_min=1), now=0
    )
    checks = {120: EMPTY, 140: EMPTY, 160: EMPTY, 180: EMPTY} | {
        240: EMPTY,
        300: EMPTY,
        360: EMPTY,
        420: PERSON,
    }

    # act
    run = simulate(tracker, until=420, inputs=[0], checks=checks)

    # assert
    assert run.transitions == [
        Transition(0, "left", AWAY),
        Transition(420, "returned_camera", SITTING),
    ]


def test_camera_checks_stop_ten_minutes_after_leaving() -> None:
    # arrange
    tracker = PresenceTracker(
        Settings(camera_after_min=2, camera_every_min=1, confirm_min=1), now=0
    )
    # уход решён в 180, дальше раз в минуту до 780
    checks = {120: EMPTY, 140: EMPTY, 160: EMPTY, 180: EMPTY} | dict.fromkeys(
        range(240, 781, 60), EMPTY
    )

    # act
    run = simulate(tracker, until=3600, inputs=[0], checks=checks)

    # assert
    assert run.camera_wanted == wanted_only_at(checks, until=3600)


def test_busy_camera_while_away_is_not_a_return() -> None:
    # arrange
    tracker = PresenceTracker(
        Settings(camera_after_min=2, camera_every_min=1, confirm_min=1), now=0
    )
    checks = {120: EMPTY, 140: EMPTY, 160: EMPTY, 180: EMPTY} | dict.fromkeys(
        range(240, 781, 60), BUSY
    )

    # act
    run = simulate(tracker, until=780, inputs=[0], checks=checks)

    # assert
    assert run.transitions == [Transition(0, "left", AWAY)]


def test_busy_camera_confirms_presence() -> None:
    # arrange
    tracker = PresenceTracker(
        Settings(camera_after_min=2, camera_every_min=1, confirm_min=1, no_input_limit_min=120),
        now=0,
    )
    checks = dict.fromkeys(range(120, 3541, 60), BUSY) | {
        3600: EMPTY,
        3620: EMPTY,
        3640: EMPTY,
        3660: EMPTY,
    }

    # act
    run = simulate(tracker, until=3660, inputs=[0], checks=checks)

    # assert
    assert run.transitions == [Transition(3540, "left", AWAY)]


def test_busy_camera_without_input_for_two_hours_is_not_sitting() -> None:
    # arrange
    tracker = PresenceTracker(
        Settings(camera_after_min=2, camera_every_min=1, no_input_limit_min=120), now=0
    )
    checks = dict.fromkeys(range(120, 7141, 60), BUSY)

    # act
    run = simulate(tracker, until=9000, inputs=[0], checks=checks)

    # assert
    assert run.transitions == [Transition(0, "no_input", AWAY)]
    assert run.camera_wanted == wanted_only_at(checks, until=9000)


def test_person_seen_without_input_for_two_hours_stays_sitting() -> None:
    # arrange
    tracker = PresenceTracker(
        Settings(camera_after_min=2, camera_every_min=1, no_input_limit_min=120), now=0
    )
    checks = dict.fromkeys(range(120, 7141, 60), PERSON)

    # act
    run = simulate(tracker, until=7200, inputs=[0], checks=checks)

    # assert
    assert run.transitions == [Transition(7140, "no_input", AWAY)]
    assert run.camera_wanted == wanted_only_at(checks, until=7200)


def test_no_input_limit_comes_from_settings() -> None:
    # arrange
    tracker = PresenceTracker(Settings(camera_after_min=30, no_input_limit_min=10), now=0)

    # act
    run = simulate(tracker, until=600, inputs=[0], checks={})

    # assert
    assert run.transitions == [Transition(0, "no_input", AWAY)]


def test_unavailable_camera_means_away_15_minutes_after_last_confirmation() -> None:
    # arrange
    tracker = PresenceTracker(Settings(camera_after_min=2, camera_every_min=1), now=0)
    checks = dict.fromkeys(range(120, 841, 60), UNAVAILABLE)

    # act
    run = simulate(tracker, until=900, inputs=[0], checks=checks)

    # assert
    assert run.transitions == [Transition(0, "camera_fault", AWAY)]
    assert tracker.fault is True


def test_unavailable_camera_interrupts_confirmation() -> None:
    # arrange
    tracker = PresenceTracker(
        Settings(camera_after_min=2, camera_every_min=1, confirm_min=1), now=0
    )
    checks = {120: EMPTY, 140: UNAVAILABLE} | {200: EMPTY, 220: EMPTY, 240: EMPTY, 260: EMPTY}

    # act
    run = simulate(tracker, until=260, inputs=[0], checks=checks)

    # assert
    assert run.transitions == [Transition(0, "left", AWAY)]
    assert run.camera_wanted == wanted_only_at(checks, until=260)


@pytest.mark.parametrize("check", [PERSON, EMPTY, BUSY])
def test_camera_answer_after_failure_clears_fault(check: Check) -> None:
    # arrange
    tracker = PresenceTracker(Settings(camera_after_min=2, camera_every_min=1), now=0)

    # act
    simulate(tracker, until=180, inputs=[0], checks={120: UNAVAILABLE, 180: check})

    # assert
    assert tracker.fault is False


def test_custom_timings_set_camera_schedule() -> None:
    # arrange
    tracker = PresenceTracker(
        Settings(camera_after_min=3, camera_every_min=2, confirm_min=0.5), now=0
    )
    checks = {180: PERSON, 300: EMPTY, 310: EMPTY, 320: EMPTY, 330: EMPTY}

    # act
    run = simulate(tracker, until=330, inputs=[0], checks=checks)

    # assert
    assert run.camera_wanted == wanted_only_at(checks, until=330)


def test_open_reminder_window_brings_first_check_to_20_seconds() -> None:
    # arrange
    tracker = PresenceTracker(Settings(camera_after_min=2, camera_every_min=1), now=0)
    tracker.window_open = True
    checks = {20: PERSON}

    # act
    run = simulate(tracker, until=75, inputs=[0], checks=checks)

    # assert
    assert run.camera_wanted == wanted_only_at(checks, until=75)


def test_unknown_idle_time_falls_back_to_camera() -> None:
    # arrange
    tracker = PresenceTracker(Settings(camera_after_min=2), now=0)

    # act
    for now in range(5, 121, 5):
        tracker.tick(now, None)
    wanted = tracker.wants_camera(120)

    # assert
    assert wanted is True


def test_sleep_is_absence_and_stale_idle_time_is_not_a_return() -> None:
    # arrange
    tracker = PresenceTracker(Settings(camera_after_min=2), now=0)
    simulate(tracker, until=300, inputs=range(0, 301, 5), checks={})

    # act: опросы после часа сна; первый сообщает о вводе в 3895, ещё до решения об уходе
    after_wake = [tracker.tick(3900, 5), tracker.tick(3905, 10), tracker.tick(3910, 1)]

    # assert
    assert after_wake == [
        [Transition(300, "sleep", AWAY)],
        [],
        [Transition(3909, "returned", SITTING)],
    ]


def test_sleep_while_away_changes_nothing() -> None:
    # arrange
    tracker = PresenceTracker(Settings(camera_after_min=2, confirm_min=1), now=0)
    simulate(
        tracker,
        until=180,
        inputs=[0],
        checks={120: EMPTY, 140: EMPTY, 160: EMPTY, 180: EMPTY},
    )

    # act
    transitions = tracker.tick(3780, 3780)

    # assert
    assert transitions == []


def test_empty_answer_to_check_started_before_input_is_dropped() -> None:
    # arrange: проверка, начатая в 180, ещё идёт, когда в 184 появляется ввод
    tracker = PresenceTracker(Settings(camera_after_min=2, camera_every_min=1), now=0)
    simulate(tracker, until=185, inputs=[0, 184], checks={120: PERSON})

    # act
    transitions = tracker.camera_result(186, EMPTY, requested_at=180)

    # assert
    assert transitions == []
    assert tracker.confirming is False


@pytest.mark.parametrize("check", [EMPTY, PERSON])
def test_answer_to_check_started_before_pause_is_dropped(check: Check) -> None:
    # arrange: проверка, начатая в 120, ещё идёт, когда в 121 начинается пауза
    tracker = PresenceTracker(Settings(camera_after_min=2), now=0)
    simulate(tracker, until=120, inputs=[0], checks={})
    tracker.pause(121, None)

    # act
    transitions = tracker.camera_result(122, check, requested_at=120)

    # assert
    assert transitions == []
    assert (tracker.state, tracker.confirming) == (PAUSED, False)


def test_person_answer_to_check_started_before_sleep_is_dropped() -> None:
    # arrange: проверка, начатая в 120, ещё идёт, когда компьютер засыпает на час
    tracker = PresenceTracker(Settings(camera_after_min=2), now=0)
    simulate(tracker, until=120, inputs=[0], checks={})
    tracker.tick(3720, 3720)

    # act
    transitions = tracker.camera_result(3721, PERSON, requested_at=120)

    # assert
    assert (transitions, tracker.state) == ([], AWAY)


def test_person_answer_to_check_started_before_no_input_limit_is_dropped() -> None:
    # arrange: проверка, начатая в 540, ещё идёт, когда в 600 срабатывает предел без ввода
    tracker = PresenceTracker(
        Settings(camera_after_min=2, camera_every_min=1, no_input_limit_min=10), now=0
    )
    simulate(tracker, until=600, inputs=[0], checks=dict.fromkeys(range(120, 481, 60), BUSY))

    # act
    transitions = tracker.camera_result(601, PERSON, requested_at=540)

    # assert
    assert (transitions, tracker.state) == ([], AWAY)


@pytest.mark.parametrize(
    ("camera_after_min", "idle", "state"),
    [
        pytest.param(2, 1, SITTING, id="input_a_second_ago"),
        pytest.param(2, 500, AWAY, id="no_input_longer_than_camera_delay"),
        pytest.param(10, 500, SITTING, id="no_input_shorter_than_camera_delay"),
    ],
)
def test_pause_ends_by_recent_input(camera_after_min: float, idle: float, state: State) -> None:
    # arrange
    tracker = PresenceTracker(Settings(camera_after_min=camera_after_min), now=0)

    # act
    transitions = [tracker.pause(100, 1900), tracker.tick(1900, idle)]

    # assert
    assert transitions == [
        [Transition(100, "pause", PAUSED)],
        [Transition(1900, "resume", state)],
    ]


def test_manual_resume_starts_sitting_from_zero() -> None:
    # arrange
    tracker = PresenceTracker(Settings(camera_after_min=2), now=0)
    tracker.pause(100, None)
    tracker.tick(1000, 1000)

    # act
    transitions = tracker.resume(1002)

    # assert
    assert transitions == [Transition(1002, "resume", SITTING)]
    assert tracker.sitting_seconds(1062) == 60


def test_resume_after_pause_already_ended_changes_nothing() -> None:
    # arrange
    tracker = PresenceTracker(Settings(camera_after_min=2), now=0)
    tracker.pause(100, 1900)
    tracker.tick(1900, 1)

    # act
    transitions = tracker.resume(1901)

    # assert
    assert transitions == []


def test_stop_ends_period_now() -> None:
    # arrange
    tracker = PresenceTracker(Settings(), now=0)

    # act
    transitions = tracker.stop(50)

    # assert
    assert transitions == [Transition(50, "quit", None)]
