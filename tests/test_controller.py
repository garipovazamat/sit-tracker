"""Контроллер вместе с настоящими журналом, трекером, расписанием предупреждений и часами.

Время — в секундах от запуска программы, а где важен день — московское.
"""

import logging
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any, NamedTuple
from unittest.mock import Mock, call

import pytest

from common import AWAY, MOSCOW, PAUSED, SITTING, broken_journal, moscow, read
from sit_tracker.camera import CheckResult
from sit_tracker.controller import Controller, Status
from sit_tracker.journal import Journal
from sit_tracker.presence import Check
from sit_tracker.settings import Mode, Settings
from sit_tracker.system import Clock

PERSON, EMPTY, BUSY, UNAVAILABLE = Check.PERSON, Check.EMPTY, Check.BUSY, Check.UNAVAILABLE

type Answer = Callable[[CheckResult], None]


class Notification(NamedTuple):
    minutes: int
    sound: bool


class Window(NamedTuple):
    minutes: int
    fullscreen: bool


class FakeView:
    """Запоминает, что показал контроллер."""

    def __init__(self) -> None:
        self.status: Status | None = None
        self.shown: list[Notification | Window] = []
        """Предупреждения по порядку."""
        self.window_is_open = False
        self.question_sounds: list[bool] = []
        """Был ли звук у каждого вечернего вопроса."""

    @property
    def questions(self) -> int:
        """Сколько раз задан вечерний вопрос."""
        return len(self.question_sounds)

    def show_status(self, s: Status) -> None:
        self.status = s

    def notify(self, minutes: int, sound: bool) -> None:
        self.shown.append(Notification(minutes, sound))

    def open_window(self, minutes: int, fullscreen: bool) -> None:
        self.shown.append(Window(minutes, fullscreen))
        self.window_is_open = True

    def close_window(self) -> None:
        self.window_is_open = False

    def ask_wellbeing(self, sound: bool) -> None:
        self.question_sounds.append(sound)


class Desk:
    """Рабочее место: контроллер с поддельными вводом, камерой и ходом времени.

    Контроллер опрашивается каждые 5 секунд после start.
    """

    def __init__(self, journal: Journal, settings: Settings, start: float = 0) -> None:
        self.now = start
        self.last_input = start
        self.idle: Callable[[], float | None] = lambda: self.now - self.last_input
        self.checks_requested: list[float] = []
        """Моменты, когда контроллер просил проверку камерой."""
        self.unanswered: list[Answer] = []
        """Проверки камерой, на которые ещё нет ответа."""
        self.start_check: Callable[[Answer], None] = self.unanswered.append
        self.in_call = False
        self.asked_about_call: list[float] = []
        """Моменты, когда контроллер спрашивал, идёт ли звонок."""
        self.view = FakeView()
        self.controller = Controller(
            settings,
            journal,
            self.view,
            Clock(wall=lambda: start, boot=lambda: self.now),
            lambda: self.idle(),
            self._start_check,
            self._in_call,
            MOSCOW,
        )

    def type_until(self, moment: float) -> None:
        """Человек печатает: к каждому опросу есть новый ввод."""
        for now in self._polls_until(moment):
            self.now = self.last_input = now
            self.controller.step()

    def be_still_until(self, moment: float, camera: Check) -> None:
        """Ввода нет, камера сразу отвечает camera."""
        for now in self._polls_until(moment):
            self.now = now
            self.controller.step()
            self.answer(camera)

    def poll_until(self, moment: float) -> None:
        """Время идёт, контроллер опрашивается, а больше ничего не происходит."""
        for now in self._polls_until(moment):
            self.now = now
            self.controller.step()

    def answer(self, camera: Check) -> None:
        """Отвечает camera на все начатые проверки."""
        answers = self.unanswered.copy()
        self.unanswered.clear()
        for done in answers:
            done(CheckResult(camera, confidence=None, seconds=1.0))

    def _polls_until(self, moment: float) -> range:
        return range(int(self.now) + 5, int(moment) + 1, 5)

    def _start_check(self, done: Answer) -> None:
        self.checks_requested.append(self.now)
        self.start_check(done)

    def _in_call(self) -> bool:
        self.asked_about_call.append(self.now)
        return self.in_call


def read_periods(path: Path) -> list[tuple[Any, ...]]:
    """Периоды журнала по порядку: вид, начало, конец, чем закончился."""
    return read(path, "SELECT kind, started_at, ended_at, end_reason FROM periods ORDER BY id")


def test_escalating_reminders_are_shown_and_recorded(journal: Journal, db_path: Path) -> None:
    # arrange
    desk = Desk(
        journal,
        Settings(limit_min=30, repeat_min=5, mode=Mode.ESCALATING, sound_enabled=True),
        start=moscow(26, 10, 0),
    )

    # act
    desk.type_until(moscow(26, 10, 40))

    # assert
    assert desk.view.shown == [
        Notification(30, sound=False),
        Notification(35, sound=True),
        Window(40, fullscreen=False),
    ]
    assert read(
        db_path, "SELECT at, sat_s, limit_s, mode, level, reaction FROM reminders ORDER BY id"
    ) == [
        (moscow(26, 10, 30), 1800, 1800, "escalating", "notify", "none"),
        (moscow(26, 10, 35), 2100, 1800, "escalating", "sound", "none"),
        (moscow(26, 10, 40), 2400, 1800, "escalating", "window", "none"),
    ]


def test_window_is_not_repeated_until_snoozed_and_comes_back_repeat_interval_later(
    journal: Journal, db_path: Path
) -> None:
    # arrange: окно открылось на 30-й минуте и остаётся открытым на 35-й
    desk = Desk(journal, Settings(limit_min=30, repeat_min=5, mode=Mode.HARD))
    desk.type_until(37 * 60)

    # act
    desk.controller.snooze()
    open_after_snooze = desk.view.window_is_open
    desk.type_until(42 * 60)

    # assert
    assert open_after_snooze is False
    assert desk.view.shown == [Window(30, fullscreen=True), Window(42, fullscreen=True)]
    assert read(db_path, "SELECT reaction FROM reminders ORDER BY id") == [("snoozed",), ("none",)]


def test_window_closes_and_reminder_is_marked_stood_when_user_leaves(
    journal: Journal, db_path: Path
) -> None:
    # arrange
    desk = Desk(journal, Settings(limit_min=30, camera_after_min=2, confirm_min=1, mode=Mode.HARD))
    desk.type_until(1800)

    # act: при открытом окне трекер просит первую проверку через 20 с без ввода вместо 2 минут;
    # ещё три, с шагом 20 с, подтверждают уход
    desk.be_still_until(1880, camera=EMPTY)

    # assert
    assert desk.view.shown == [Window(30, fullscreen=True)]
    assert desk.view.window_is_open is False
    assert desk.checks_requested == [1820, 1840, 1860, 1880]
    assert read(db_path, "SELECT reaction FROM reminders") == [("stood",)]
    assert read_periods(db_path) == [("sitting", 0, 1800, "left"), ("away", 1800, None, None)]


def test_open_window_does_not_make_camera_checks_more_frequent(journal: Journal) -> None:
    # arrange: окно открылось в 1800 и остаётся открытым; без него предупреждения повторялись бы
    # каждую минуту, начиная с 1860
    desk = Desk(journal, Settings(limit_min=30, repeat_min=1, camera_every_min=5, mode=Mode.HARD))
    desk.type_until(1800)

    # act
    desk.be_still_until(2420, camera=PERSON)

    # assert: первая проверка через 20 с без ввода, следующие каждые 5 минут, как в настройках
    assert desk.view.shown == [Window(30, fullscreen=True)]
    assert desk.checks_requested == [1820, 2120, 2420]


def test_snoozed_reminder_stays_snoozed_when_user_leaves(journal: Journal, db_path: Path) -> None:
    # arrange
    desk = Desk(
        journal,
        Settings(limit_min=30, repeat_min=5, camera_after_min=2, confirm_min=1, mode=Mode.HARD),
    )
    desk.type_until(1800)
    desk.controller.snooze()

    # act: проверки в 1920, 1940, 1960 и 1980; следующее предупреждение было бы в 2100
    desk.be_still_until(1980, camera=EMPTY)

    # assert
    assert desk.view.status.state is AWAY
    assert read(db_path, "SELECT reaction FROM reminders") == [("snoozed",)]


def test_reminders_start_over_after_return(journal: Journal) -> None:
    # arrange: предупреждение на 30-й минуте, потом человек ушёл
    desk = Desk(
        journal,
        Settings(
            limit_min=30,
            repeat_min=5,
            camera_after_min=2,
            confirm_min=1,
            mode=Mode.ESCALATING,
            sound_enabled=True,
        ),
    )
    desk.type_until(1800)
    desk.be_still_until(2400, camera=EMPTY)
    state_before_return = desk.view.status.state

    # act: вернулся в 2405 и сидит ещё 30 минут
    desk.type_until(2405 + 1800)

    # assert: если бы счёт продолжился, второе предупреждение было бы со звуком
    assert state_before_return is AWAY
    assert desk.view.shown == [Notification(30, sound=False), Notification(30, sound=False)]


def test_reminder_waits_while_leaving_is_being_confirmed(journal: Journal) -> None:
    # arrange: последний ввод в 1675, в 1795 камера никого не увидела, следующая проверка в 1815
    desk = Desk(
        journal,
        Settings(
            limit_min=30, camera_after_min=2, confirm_min=1, mode=Mode.SOFT, sound_enabled=True
        ),
    )
    desk.type_until(1675)
    desk.be_still_until(1805, camera=EMPTY)
    shown_while_confirming = list(desk.view.shown)

    # act
    desk.type_until(1810)

    # assert
    assert shown_while_confirming == []
    assert desk.view.shown == [Notification(30, sound=True)]


@pytest.mark.parametrize(
    "mode",
    [
        pytest.param(Mode.ESCALATING, id="escalating"),
        pytest.param(Mode.HARD, id="hard"),
    ],
)
def test_first_reminder_is_not_given_in_empty_room(
    journal: Journal, db_path: Path, mode: Mode
) -> None:
    # arrange: человек ушёл за минуту до предупреждения, а без предупреждения камера включилась
    # бы только через 2 минуты без ввода, в 1860
    desk = Desk(journal, Settings(limit_min=30, camera_after_min=2, confirm_min=3, mode=mode))
    desk.type_until(1740)

    # act
    desk.be_still_until(1980, camera=EMPTY)

    # assert: проверка пришлась на срок предупреждения, а дальше уход подтверждают обычные три,
    # каждая через минуту: ждущее предупреждение их не учащает
    assert desk.view.shown == []
    assert desk.checks_requested == [1800, 1860, 1920, 1980]
    assert read_periods(db_path) == [("sitting", 0, 1740, "left"), ("away", 1740, None, None)]


def test_reminder_is_not_repeated_in_empty_room(journal: Journal, db_path: Path) -> None:
    # arrange: предупреждение на 30-й минуте застало человека, через 5 секунд он ушёл; повторы
    # каждую минуту наступают раньше, чем камера включилась бы сама, через 2 минуты без ввода
    desk = Desk(
        journal,
        Settings(
            limit_min=30,
            repeat_min=1,
            camera_after_min=2,
            confirm_min=1,
            mode=Mode.SOFT,
            sound_enabled=True,
        ),
    )
    desk.type_until(1805)

    # act
    desk.be_still_until(1925, camera=EMPTY)

    # assert: камера включилась к первому повтору, и три проверки подтвердили уход
    assert desk.view.shown == [Notification(30, sound=True)]
    assert desk.checks_requested == [1860, 1880, 1900, 1920]
    assert read_periods(db_path) == [("sitting", 0, 1805, "left"), ("away", 1805, None, None)]


@pytest.mark.parametrize(
    "camera",
    [
        pytest.param(PERSON, id="user_is_seen"),
        pytest.param(BUSY, id="camera_is_busy"),
        pytest.param(UNAVAILABLE, id="camera_fails"),
    ],
)
def test_reminder_waits_for_camera_when_there_was_no_input_for_25_seconds(
    journal: Journal, camera: Check
) -> None:
    # arrange: последнему вводу предупреждение верит 20 секунд, а здесь их прошло 25
    desk = Desk(
        journal,
        Settings(limit_min=30, camera_after_min=2, mode=Mode.SOFT, sound_enabled=True),
    )
    desk.type_until(1775)
    desk.poll_until(1800)
    shown_before_answer = list(desk.view.shown)

    # act
    desk.now = 1802
    desk.answer(camera)

    # assert
    assert shown_before_answer == []
    assert desk.view.shown == [Notification(30, sound=True)]
    assert desk.checks_requested == [1800]


def test_reminder_waits_for_answer_to_check_started_before_it(journal: Journal) -> None:
    # arrange: последний ввод в 1675, обычная проверка начата в 1795, предупреждение наступает
    # в 1800
    desk = Desk(
        journal,
        Settings(limit_min=30, camera_after_min=2, mode=Mode.SOFT, sound_enabled=True),
    )
    desk.type_until(1675)
    desk.poll_until(1800)
    shown_before_answer = list(desk.view.shown)

    # act
    desk.now = 1802
    desk.answer(PERSON)

    # assert
    assert shown_before_answer == []
    assert desk.view.shown == [Notification(30, sound=True)]
    assert desk.checks_requested == [1795]


@pytest.mark.parametrize(
    ("last_input", "camera", "checks"),
    [
        pytest.param(1780, EMPTY, [], id="input_20_seconds_ago"),
        pytest.param(1660, PERSON, [1780], id="user_seen_20_seconds_ago"),
        pytest.param(1660, UNAVAILABLE, [1780], id="camera_failed_20_seconds_ago"),
        pytest.param(1655, PERSON, [1775, 1800], id="user_seen_25_seconds_ago"),
        pytest.param(1655, UNAVAILABLE, [1775, 1800], id="camera_failed_25_seconds_ago"),
    ],
)
def test_camera_checks_before_reminder_only_if_input_or_its_answer_is_older_than_20_seconds(
    journal: Journal, last_input: float, camera: Check, checks: list[float]
) -> None:
    # arrange: предупреждение наступит в 1800. Обычная проверка — через 2 минуты без ввода: после
    # ввода в 1660 это 1780, после ввода в 1655 — 1775; следующая обычная — ещё через минуту
    desk = Desk(
        journal,
        Settings(
            limit_min=30,
            camera_after_min=2,
            camera_every_min=1,
            mode=Mode.SOFT,
            sound_enabled=True,
        ),
    )
    desk.type_until(last_input)

    # act
    desk.be_still_until(1800, camera=camera)

    # assert
    assert desk.view.shown == [Notification(30, sound=True)]
    assert desk.checks_requested == checks


@pytest.mark.parametrize(
    "camera",
    [
        pytest.param(PERSON, id="user_is_seen_again"),
        pytest.param(UNAVAILABLE, id="camera_fails"),
    ],
)
def test_reminder_held_by_empty_answer_is_given_when_next_check_does_not_confirm_leaving(
    journal: Journal, camera: Check
) -> None:
    # arrange: в 1800 камера никого не увидела, следующая проверка через 1 мин / 3 = 20 с
    desk = Desk(
        journal,
        Settings(
            limit_min=30, camera_after_min=2, confirm_min=1, mode=Mode.SOFT, sound_enabled=True
        ),
    )
    desk.type_until(1775)
    desk.be_still_until(1815, camera=EMPTY)
    shown_while_confirming = list(desk.view.shown)

    # act
    desk.be_still_until(1820, camera=camera)

    # assert
    assert shown_while_confirming == []
    assert desk.view.shown == [Notification(30, sound=True)]


def test_hung_camera_delays_only_first_reminder_and_only_by_15_seconds(journal: Journal) -> None:
    # arrange: проверка начата в 1800, когда наступило предупреждение, и не отвечает
    desk = Desk(
        journal,
        Settings(
            limit_min=30, repeat_min=5, camera_after_min=2, mode=Mode.SOFT, sound_enabled=True
        ),
    )
    desk.type_until(1775)
    desk.poll_until(1810)
    shown_before_timeout = list(desk.view.shown)

    # act: повтор наступает через 5 минут после первого предупреждения, в 2115
    desk.poll_until(1815)
    shown_after_timeout = list(desk.view.shown)
    desk.poll_until(2115)

    # assert
    assert shown_before_timeout == []
    assert shown_after_timeout == [Notification(30, sound=True)]
    assert desk.view.shown == [Notification(30, sound=True), Notification(35, sound=True)]


def test_input_gives_waiting_reminder_without_camera_answer(journal: Journal) -> None:
    # arrange: предупреждение ждёт ответа на проверку, начатую в 1800
    desk = Desk(
        journal,
        Settings(limit_min=30, camera_after_min=2, mode=Mode.SOFT, sound_enabled=True),
    )
    desk.type_until(1775)
    desk.poll_until(1800)
    shown_before_input = list(desk.view.shown)

    # act
    desk.last_input = 1803
    desk.poll_until(1805)

    # assert
    assert shown_before_input == []
    assert desk.view.shown == [Notification(30, sound=True)]


@pytest.mark.parametrize(
    "command",
    [
        pytest.param(lambda controller: controller.pause(minutes=30), id="pause"),
        pytest.param(
            lambda controller: controller.apply_settings(
                Settings(limit_min=45, camera_after_min=2, mode=Mode.SOFT)
            ),
            id="raised_limit",
        ),
    ],
)
def test_waiting_reminder_cancelled_by_user_is_not_given_after_camera_answer(
    journal: Journal, command: Callable[[Controller], None]
) -> None:
    # arrange: предупреждение ждёт ответа на проверку, начатую в 1800
    desk = Desk(journal, Settings(limit_min=30, camera_after_min=2, mode=Mode.SOFT))
    desk.type_until(1775)
    desk.poll_until(1800)

    # act: команда из меню — тоже ввод
    desk.now = desk.last_input = 1801
    command(desk.controller)
    desk.now = 1802
    desk.answer(PERSON)

    # assert
    assert desk.view.shown == []


def test_reminder_is_given_once_and_at_once_when_check_fails_without_starting(
    journal: Journal,
) -> None:
    # arrange: модели распознавания не скачаны, проверять нечем, и программа отвечает
    # «недоступна» прямо из start_check, не начиная проверку
    desk = Desk(
        journal,
        Settings(limit_min=30, camera_after_min=2, mode=Mode.SOFT, sound_enabled=True),
    )
    desk.start_check = lambda done: done(CheckResult(UNAVAILABLE, confidence=None, seconds=0.0))
    desk.type_until(1775)

    # act
    desk.poll_until(1800)
    shown_at_once = list(desk.view.shown)
    desk.poll_until(1810)

    # assert
    assert shown_at_once == [Notification(30, sound=True)]
    assert desk.view.shown == [Notification(30, sound=True)]
    assert desk.checks_requested == [1800]


def test_reminder_waits_for_check_even_if_camera_failed_before_last_input(
    journal: Journal,
) -> None:
    # arrange: в 720 камера ответила «недоступна», потом человек печатал и в 1740 ушёл
    desk = Desk(journal, Settings(limit_min=30, camera_after_min=2, confirm_min=1, mode=Mode.SOFT))
    desk.type_until(600)
    desk.be_still_until(720, camera=UNAVAILABLE)
    desk.type_until(1740)

    # act
    desk.be_still_until(1860, camera=EMPTY)

    # assert
    assert desk.view.shown == []
    assert desk.checks_requested == [720, 1800, 1820, 1840, 1860]
    assert desk.view.status.state is AWAY


def test_checks_for_reminders_do_not_bring_regular_checks_closer(journal: Journal) -> None:
    # arrange: человек читает с 1740; обычные проверки, раз в минуту, начнутся через 10 минут
    # без ввода, в 2340
    desk = Desk(
        journal,
        Settings(
            limit_min=30,
            repeat_min=5,
            camera_after_min=10,
            camera_every_min=1,
            mode=Mode.SOFT,
            sound_enabled=True,
        ),
    )
    desk.type_until(1740)

    # act
    desk.be_still_until(2340, camera=PERSON)

    # assert: до 2340 камера включалась только к предупреждениям
    assert desk.view.shown == [Notification(30, sound=True), Notification(35, sound=True)]
    assert desk.checks_requested == [1800, 2100, 2340]


def test_single_camera_failure_before_reminder_does_not_end_sitting_of_reading_user(
    journal: Journal, db_path: Path
) -> None:
    # arrange: человек читает с 1770, и перед предупреждением камера один раз отказала. Обычные
    # проверки начались бы только через 30 минут без ввода, в 3570, а человек, которого после
    # отказа камеры ничто не подтвердило, считается ушедшим уже через 15 минут, в 2670
    desk = Desk(
        journal,
        Settings(
            limit_min=30, repeat_min=30, camera_after_min=30, camera_every_min=1, mode=Mode.SOFT
        ),
    )
    desk.type_until(1770)
    desk.be_still_until(1800, camera=UNAVAILABLE)

    # act
    desk.be_still_until(2670, camera=PERSON)

    # assert: после отказа камера включилась снова через минуту, как повторяются обычные
    # проверки, и увидела человека; дальше ждёт их срока
    assert desk.checks_requested == [1800, 1860]
    assert read_periods(db_path) == [("sitting", 0, None, None)]


@pytest.mark.parametrize(
    ("mode", "asked_about_call"),
    [
        pytest.param(Mode.SOFT, [30 * 60, 35 * 60, 40 * 60], id="soft"),
        # Первое предупреждение здесь и без звонка тихое.
        pytest.param(Mode.ESCALATING, [35 * 60, 40 * 60], id="escalating"),
        pytest.param(Mode.HARD, [30 * 60, 35 * 60, 40 * 60], id="hard"),
    ],
)
def test_every_reminder_during_call_is_quiet_notification(
    journal: Journal, db_path: Path, mode: Mode, asked_about_call: list[float]
) -> None:
    # arrange
    desk = Desk(journal, Settings(limit_min=30, repeat_min=5, mode=mode, sound_enabled=True))
    desk.in_call = True

    # act
    desk.type_until(40 * 60)

    # assert
    assert desk.view.shown == [
        Notification(30, sound=False),
        Notification(35, sound=False),
        Notification(40, sound=False),
    ]
    assert read(db_path, "SELECT level FROM reminders ORDER BY id") == [
        ("notify",),
        ("notify",),
        ("notify",),
    ]
    # Вопрос о звонке запускает чужую программу и держит интерфейс, поэтому он задаётся, только
    # когда наступило предупреждение громче тихого уведомления.
    assert desk.asked_about_call == asked_about_call


def test_camera_answer_is_recorded_with_time_when_check_started(
    journal: Journal, db_path: Path
) -> None:
    # arrange: запуск считается вводом, поэтому первая проверка через 2 минуты после него
    desk = Desk(journal, Settings(camera_after_min=2))
    desk.poll_until(120)

    # act
    desk.now = 122
    desk.unanswered.pop()(CheckResult(PERSON, confidence=0.93, seconds=1.5))

    # assert
    assert read(db_path, "SELECT at, result, confidence, seconds FROM camera_checks") == [
        (120, "person", 0.93, 1.5)
    ]


def test_empty_answer_is_ignored_when_user_typed_during_check(
    journal: Journal, db_path: Path
) -> None:
    # arrange: в 720, 740 и 760 камера никого не увидела, четвёртая проверка начата в 780
    desk = Desk(journal, Settings(camera_after_min=2, confirm_min=1))
    desk.type_until(600)
    desk.be_still_until(775, camera=EMPTY)
    desk.poll_until(780)

    # act: ввод в 783, ответ камеры в 784, и только потом опрос, в 789
    desk.last_input = 783
    desk.now = 784
    desk.answer(EMPTY)
    desk.poll_until(899)

    # assert: ввод начал счёт ответов «никого» заново, поэтому засчитанный ответ был бы не
    # четвёртым, а первым: не уход, а новая проверка через 20 с; без него она будет через
    # 2 минуты после ввода, в 903
    assert desk.checks_requested == [720, 740, 760, 780]
    assert desk.view.status.state is SITTING
    assert read_periods(db_path) == [("sitting", 0, None, None)]


def test_hung_camera_is_fault_in_15_seconds_and_absence_15_minutes_after_last_input(
    journal: Journal, db_path: Path
) -> None:
    # arrange: проверка начата в 720 и не отвечает; предел без ввода, 120 минут, далеко
    desk = Desk(journal, Settings(camera_after_min=2, camera_every_min=1, no_input_limit_min=120))
    desk.type_until(600)
    desk.poll_until(730)
    fault_before_timeout = desk.view.status.fault

    # act: проходит 15 с без ответа, а в 1500 — 15 минут после последнего ввода в 600
    desk.poll_until(735)
    fault_after_timeout = desk.view.status.fault
    desk.poll_until(1495)
    state_before_15_minutes = desk.view.status.state
    desk.poll_until(1500)
    state_after_15_minutes = desk.view.status.state

    # assert: пока первая проверка не вернулась, вторая не начинается
    assert (fault_before_timeout, fault_after_timeout) == (False, True)
    assert (state_before_15_minutes, state_after_15_minutes) == (SITTING, AWAY)
    assert desk.checks_requested == [720]
    assert read(db_path, "SELECT at, result, confidence, seconds FROM camera_checks") == [
        (720, "unavailable", None, 15)
    ]
    assert read_periods(db_path) == [("sitting", 0, 600, "camera_fault"), ("away", 600, None, None)]


def test_hung_camera_is_fault_even_when_user_types_again(journal: Journal, db_path: Path) -> None:
    # arrange: проверка начата в 720 и не отвечает, а человек снова печатает до 735;
    # предел без ввода, 120 минут, далеко
    desk = Desk(journal, Settings(camera_after_min=2, camera_every_min=1, no_input_limit_min=120))
    desk.type_until(600)
    desk.poll_until(720)
    desk.type_until(735)
    fault_while_typing = desk.view.status.fault

    # act: ввода больше нет 15 минут
    desk.poll_until(735 + 15 * 60)

    # assert
    assert fault_while_typing is True
    assert read_periods(db_path) == [("sitting", 0, 735, "camera_fault"), ("away", 735, None, None)]


def test_late_answer_of_hung_camera_is_not_presence_but_allows_next_check(
    journal: Journal, db_path: Path
) -> None:
    # arrange: проверка начата в 720, в 735 признана зависшей; трекер просит камеру каждую
    # минуту, но в 795 и 855 новая проверка не начинается: прежняя ещё не вернулась;
    # предел без ввода, 120 минут, далеко
    desk = Desk(journal, Settings(camera_after_min=2, camera_every_min=1, no_input_limit_min=120))
    desk.type_until(600)
    desk.poll_until(900)

    # act: камера ожила и сообщила, что в 720 видела человека
    desk.answer(PERSON)
    desk.poll_until(1500)

    # assert: в 915 новая проверка началась, но тоже осталась без ответа, поэтому уход через
    # 15 минут после последнего ввода в 600, а не после опоздавшего ответа
    assert desk.checks_requested == [720, 915]
    assert read_periods(db_path) == [("sitting", 0, 600, "camera_fault"), ("away", 600, None, None)]


def test_unavailable_camera_answered_at_once_is_fault_and_does_not_block_next_check(
    journal: Journal,
) -> None:
    # arrange: модели распознавания не скачаны, проверять нечем, и программа отвечает
    # «недоступна» прямо из start_check, не начиная проверку; запуск считается вводом, поэтому
    # первый запрос через 2 минуты после него
    desk = Desk(journal, Settings(camera_after_min=2, camera_every_min=1))
    desk.start_check = lambda done: done(CheckResult(UNAVAILABLE, confidence=None, seconds=0.0))

    # act
    desk.poll_until(240)

    # assert
    assert desk.checks_requested == [120, 180, 240]
    assert desk.view.status.fault is True


def test_camera_failure_before_last_input_does_not_end_sitting(
    journal: Journal, db_path: Path
) -> None:
    # arrange: через 30 минут без ввода, в 2400, камера отказала, и человек сочтён ушедшим: после
    # отказа камеры на это хватает 15 минут без подтверждений; в 2410 он вернулся. Предел без
    # ввода, 120 минут, далеко
    desk = Desk(journal, Settings(limit_min=240, camera_after_min=30, no_input_limit_min=120))
    desk.type_until(600)
    desk.be_still_until(2405, camera=UNAVAILABLE)
    desk.type_until(2410)

    # act: читает те же 15 минут, новой проверки камерой за это время не было
    desk.be_still_until(2410 + 15 * 60, camera=PERSON)

    # assert
    assert desk.checks_requested == [2400]
    assert read_periods(db_path) == [
        ("sitting", 0, 600, "camera_fault"),
        ("away", 600, 2410, "returned"),
        ("sitting", 2410, None, None),
    ]


def test_sleep_during_camera_check_is_not_sitting(journal: Journal, db_path: Path) -> None:
    # arrange: последний ввод в 600, проверка начата в 720, и компьютер сразу уснул на час
    desk = Desk(journal, Settings(camera_after_min=2))
    desk.type_until(600)
    desk.poll_until(720)

    # act: ответ проверки приходит раньше первого опроса после сна
    desk.now = 720 + 3600
    desk.answer(PERSON)
    desk.poll_until(720 + 3605)

    # assert: ответ, полученный уже после сна, не считается подтверждением даже для 720, когда
    # проверка началась; последнее подтверждение — ввод в 600
    assert read_periods(db_path) == [("sitting", 0, 600, "sleep"), ("away", 600, None, None)]


def test_check_interrupted_by_sleep_is_not_hung(journal: Journal, db_path: Path) -> None:
    # arrange: проверка начата в 720, и компьютер сразу уснул на час
    desk = Desk(journal, Settings(camera_after_min=2))
    desk.type_until(600)
    desk.poll_until(720)

    # act: первый опрос после сна приходит раньше ответа проверки
    desk.now = 720 + 3600
    desk.poll_until(720 + 3605)
    fault_before_answer = desk.view.status.fault
    desk.answer(PERSON)

    # assert
    assert fault_before_answer is False
    assert read(db_path, "SELECT at, result FROM camera_checks") == [(720, "person")]


@pytest.mark.parametrize(
    ("command", "periods_after_sitting"),
    [
        pytest.param(
            lambda controller: controller.pause(minutes=None),
            [("away", 600, 4200, "pause"), ("paused", 4200, None, None)],
            id="pause",
        ),
        pytest.param(
            lambda controller: controller.quit(), [("away", 600, 4200, "quit")], id="quit"
        ),
    ],
)
def test_command_given_right_after_sleep_does_not_count_sleep_as_sitting(
    journal: Journal,
    db_path: Path,
    command: Callable[[Controller], None],
    periods_after_sitting: list[tuple[Any, ...]],
) -> None:
    # arrange: компьютер спал с 600 до 4200, опроса после сна ещё не было
    desk = Desk(journal, Settings())
    desk.type_until(600)
    desk.now = desk.last_input = 4200

    # act
    command(desk.controller)

    # assert
    assert read_periods(db_path) == [("sitting", 0, 600, "sleep"), *periods_after_sitting]


def test_idle_time_unknown_for_minute_is_fault_until_known_again(journal: Journal) -> None:
    # arrange: до первой проверки камерой ещё далеко, и неисправность не из-за неё
    desk = Desk(journal, Settings(camera_after_min=10))
    desk.type_until(100)

    # act: с опроса в 105 время без ввода неизвестно, в 170 оно снова известно
    desk.idle = lambda: None
    desk.poll_until(160)
    fault_before_minute = desk.view.status.fault
    desk.poll_until(165)
    fault_after_minute = desk.view.status.fault
    desk.idle = lambda: 70
    desk.poll_until(170)
    fault_when_known = desk.view.status.fault

    # assert
    assert (fault_before_minute, fault_after_minute, fault_when_known) == (False, True, False)


def test_lowered_limit_reminds_at_once_and_is_recorded_for_current_sitting(
    journal: Journal, db_path: Path
) -> None:
    # arrange
    desk = Desk(journal, Settings(limit_min=30, mode=Mode.SOFT, sound_enabled=True))
    desk.type_until(15 * 60)

    # act
    desk.controller.apply_settings(Settings(limit_min=10, mode=Mode.SOFT, sound_enabled=True))
    shown_limit = desk.view.status.limit_min
    desk.controller.quit()

    # assert
    assert desk.view.shown == [Notification(15, sound=True)]
    assert shown_limit == 10
    assert read(db_path, "SELECT kind, started_at, ended_at, limit_s FROM periods") == [
        ("sitting", 0, 900, 600)
    ]


def test_new_camera_delay_applies_without_restart(journal: Journal) -> None:
    # arrange
    desk = Desk(journal, Settings(camera_after_min=2))
    desk.type_until(600)

    # act
    desk.controller.apply_settings(Settings(camera_after_min=5))
    desk.poll_until(900)

    # assert
    assert desk.checks_requested == [900]


def test_raised_limit_closes_window_and_next_one_follows_it(journal: Journal) -> None:
    # arrange
    desk = Desk(journal, Settings(limit_min=30, repeat_min=5, mode=Mode.HARD))
    desk.type_until(1800)

    # act
    desk.controller.apply_settings(Settings(limit_min=45, repeat_min=5, mode=Mode.HARD))
    open_after_change = desk.view.window_is_open
    desk.type_until(45 * 60)

    # assert
    assert open_after_change is False
    assert desk.view.shown == [Window(30, fullscreen=True), Window(45, fullscreen=True)]


def test_settings_history_begins_with_all_values_and_then_gets_only_changed(
    journal: Journal, db_path: Path
) -> None:
    # arrange: все значения отличаются от значений по умолчанию
    settings = Settings(
        limit_min=40,
        repeat_min=7,
        camera_after_min=3,
        camera_every_min=2,
        confirm_min=1.5,
        no_input_limit_min=90,
        mode=Mode.HARD,
        sound_enabled=False,
        camera="Trust",
        evening_enabled=False,
        evening_time="19:15",
    )
    desk = Desk(journal, settings)
    desk.type_until(900)

    # act
    desk.controller.apply_settings(replace(settings, limit_min=45))

    # assert
    assert read(db_path, "SELECT at, name, value FROM settings_history ORDER BY rowid") == [
        (0, "limit_min", "40"),
        (0, "repeat_min", "7"),
        (0, "camera_after_min", "3"),
        (0, "camera_every_min", "2"),
        (0, "confirm_min", "1.5"),
        (0, "no_input_limit_min", "90"),
        (0, "mode", "hard"),
        (0, "sound_enabled", "false"),
        (0, "camera", "Trust"),
        (0, "evening_enabled", "false"),
        (0, "evening_time", "19:15"),
        (900, "limit_min", "45"),
    ]


def test_pause_closes_window_and_sitting_starts_from_zero_after_pause_expires(
    journal: Journal, db_path: Path
) -> None:
    # arrange
    desk = Desk(journal, Settings(limit_min=30, repeat_min=5, mode=Mode.HARD))
    desk.type_until(1800)

    # act
    desk.controller.pause(minutes=30)
    open_after_pause = desk.view.window_is_open
    paused = desk.view.status
    desk.type_until(3600 + 1800)

    # assert
    assert open_after_pause is False
    assert (paused.state, paused.paused_until) == (PAUSED, 3600)
    assert desk.view.shown == [Window(30, fullscreen=True), Window(30, fullscreen=True)]
    assert read_periods(db_path) == [
        ("sitting", 0, 1800, "pause"),
        ("paused", 1800, 3600, "resume"),
        ("sitting", 3600, None, None),
    ]


def test_leaving_after_manual_resume_does_not_mark_reminder_given_before_pause_as_stood(
    journal: Journal, db_path: Path
) -> None:
    # arrange: предупреждение в 1800 осталось без реакции, потом пауза без срока
    desk = Desk(journal, Settings(limit_min=30, camera_after_min=2, confirm_min=1, mode=Mode.SOFT))
    desk.type_until(1800)
    desk.controller.pause(minutes=None)
    desk.type_until(1900)

    # act: проверки в 2050, 2070, 2090 и 2110
    desk.controller.resume()
    desk.type_until(1930)
    desk.be_still_until(2110, camera=EMPTY)

    # assert
    assert read_periods(db_path) == [
        ("sitting", 0, 1800, "pause"),
        ("paused", 1800, 1900, "resume"),
        ("sitting", 1900, 1930, "left"),
        ("away", 1930, None, None),
    ]
    assert read(db_path, "SELECT reaction FROM reminders") == [("none",)]


def test_quit_closes_window_and_ends_period(journal: Journal, db_path: Path) -> None:
    # arrange
    desk = Desk(journal, Settings(limit_min=30, mode=Mode.HARD))
    desk.type_until(1800)

    # act
    desk.controller.quit()

    # assert
    assert desk.view.window_is_open is False
    assert read_periods(db_path) == [("sitting", 0, 1800, "quit")]


def test_status_shows_current_sitting_and_totals_of_local_day(journal: Journal) -> None:
    # arrange: первый раз ушёл до полуночи, в 23:30, и вернулся в 23:40:05; второй раз ушёл в
    # 00:10 и вернулся в 00:20:05
    desk = Desk(
        journal,
        Settings(
            limit_min=40,
            camera_after_min=2,
            confirm_min=1,
            mode=Mode.ESCALATING,
            evening_enabled=False,
        ),
        start=moscow(26, 23, 20),
    )
    desk.type_until(moscow(26, 23, 30))
    desk.be_still_until(moscow(26, 23, 40), camera=EMPTY)
    desk.type_until(moscow(27, 0, 10))
    desk.be_still_until(moscow(27, 0, 20), camera=EMPTY)

    # act
    desk.type_until(moscow(27, 0, 45))

    # assert: за 27 декабря — 10 минут после полуночи и 24 мин 55 с после возвращения; из двух
    # уходов один
    assert desk.view.status == Status(
        state=SITTING,
        minutes=24,
        limit_min=40,
        fault=False,
        today_s=10 * 60 + 24 * 60 + 55,
        stood=1,
        mode=Mode.ESCALATING,
        paused_until=None,
        wellbeing_unanswered=False,
    )


def test_evening_question_is_asked_once_a_day_across_restarts(journal: Journal) -> None:
    # arrange: перезапуск здесь — новый контроллер на том же открытом журнале
    settings = Settings(evening_enabled=True, evening_time="18:30")
    first = Desk(journal, settings, start=moscow(26, 18, 25))
    first.type_until(moscow(26, 18, 35))
    first.controller.quit()

    # act: второй запуск в тот же вечер, третий на следующий
    same_evening = Desk(journal, settings, start=moscow(26, 18, 40))
    same_evening.type_until(moscow(26, 18, 45))
    same_evening.controller.quit()
    next_evening = Desk(journal, settings, start=moscow(27, 18, 25))
    next_evening.type_until(moscow(27, 18, 35))

    # assert
    assert first.view.questions == 1
    assert same_evening.view.questions == 0
    assert next_evening.view.questions == 1


def test_evening_question_waits_until_user_types_or_moves_mouse(journal: Journal) -> None:
    # arrange: с 18:29:30 человек читает: камера его видит, но сообщения он может не заметить
    desk = Desk(
        journal,
        Settings(camera_after_min=2, evening_enabled=True, evening_time="18:30"),
        start=moscow(26, 18, 0),
    )
    desk.type_until(moscow(26, 18, 29) + 30)
    desk.be_still_until(moscow(26, 18, 50), camera=PERSON)
    while_reading = (desk.view.status.state, desk.view.questions)

    # act
    desk.type_until(moscow(26, 18, 50) + 5)

    # assert
    assert while_reading == (SITTING, 0)
    assert desk.view.questions == 1


@pytest.mark.parametrize(
    ("sound_enabled", "in_call", "sound"),
    [
        pytest.param(True, False, True, id="sound_enabled"),
        pytest.param(False, False, False, id="sound_disabled"),
        pytest.param(True, True, False, id="call"),
    ],
)
def test_evening_question_has_sound_when_sound_is_enabled_and_there_is_no_call(
    journal: Journal, sound_enabled: bool, in_call: bool, sound: bool
) -> None:
    # arrange
    desk = Desk(
        journal,
        Settings(sound_enabled=sound_enabled, evening_enabled=True, evening_time="18:30"),
        start=moscow(26, 18, 25),
    )
    desk.in_call = in_call

    # act
    desk.type_until(moscow(26, 18, 30))

    # assert
    assert desk.view.question_sounds == [sound]


def test_evening_question_stays_unanswered_until_end_of_local_day(journal: Journal) -> None:
    # arrange: 18:30 уже прошло, поэтому вопрос задан сразу после запуска
    desk = Desk(
        journal, Settings(evening_enabled=True, evening_time="18:30"), start=moscow(26, 23, 50)
    )

    # act
    desk.type_until(moscow(27, 0) - 5)
    before_midnight = desk.view.status.wellbeing_unanswered
    desk.type_until(moscow(27, 0))
    at_midnight = desk.view.status.wellbeing_unanswered

    # assert
    assert (before_midnight, at_midnight) == (True, False)


def test_status_shows_unanswered_question_only_while_it_is_enabled_in_settings(
    journal: Journal,
) -> None:
    # arrange
    desk = Desk(
        journal, Settings(evening_enabled=True, evening_time="18:30"), start=moscow(26, 18, 25)
    )
    desk.type_until(moscow(26, 18, 35))
    asked = desk.view.status.wellbeing_unanswered

    # act
    desk.controller.apply_settings(Settings(evening_enabled=False, evening_time="18:30"))
    disabled = desk.view.status.wellbeing_unanswered
    desk.controller.apply_settings(Settings(evening_enabled=True, evening_time="18:30"))
    enabled_again = desk.view.status.wellbeing_unanswered

    # assert
    assert (asked, disabled, enabled_again) == (True, False, True)


def test_unanswered_evening_question_is_remembered_after_restart_only_on_its_day(
    journal: Journal,
) -> None:
    # arrange
    settings = Settings(evening_enabled=True, evening_time="18:30")
    first = Desk(journal, settings, start=moscow(26, 18, 25))
    first.type_until(moscow(26, 18, 35))
    first.controller.quit()

    # act
    same_evening = Desk(journal, settings, start=moscow(26, 18, 40))
    same_evening.type_until(moscow(26, 18, 45))
    same_evening.controller.quit()
    next_morning = Desk(journal, settings, start=moscow(27, 9))
    next_morning.type_until(moscow(27, 9, 5))

    # assert
    assert same_evening.view.status.wellbeing_unanswered is True
    assert next_morning.view.status.wellbeing_unanswered is False


def test_answered_evening_question_is_not_unanswered_again_after_restart(
    journal: Journal,
) -> None:
    # arrange
    settings = Settings(evening_enabled=True, evening_time="18:30")
    first = Desk(journal, settings, start=moscow(26, 18, 25))
    first.type_until(moscow(26, 18, 35))
    unanswered = first.view.status.wellbeing_unanswered
    first.controller.save_wellbeing(back=3, neck=5, head=0)
    first.controller.quit()

    # act
    same_evening = Desk(journal, settings, start=moscow(26, 18, 40))
    same_evening.type_until(moscow(26, 18, 45))

    # assert
    assert unanswered is True
    assert same_evening.view.status.wellbeing_unanswered is False


def test_wellbeing_answered_after_midnight_belongs_to_day_of_question(
    journal: Journal, db_path: Path
) -> None:
    # arrange: 18:30 уже прошло, поэтому вопрос задан сразу после запуска
    desk = Desk(
        journal, Settings(evening_enabled=True, evening_time="18:30"), start=moscow(26, 23, 50)
    )
    desk.type_until(moscow(26, 23, 51))
    questions_before_midnight = desk.view.questions
    desk.type_until(moscow(27, 0, 10))

    # act
    desk.controller.save_wellbeing(back=3, neck=5, head=0)

    # assert
    assert questions_before_midnight == 1
    assert read(db_path, "SELECT day, back, neck, head, answered_at FROM wellbeing") == [
        ("2026-12-26", 3, 5, 0, moscow(27, 0, 10))
    ]


def test_crash_while_sitting_leaves_only_confirmed_time(journal: Journal, db_path: Path) -> None:
    # arrange: последний ввод в 600; камера включилась бы только в 720
    desk = Desk(journal, Settings(camera_after_min=2))
    desk.type_until(600)
    desk.poll_until(715)

    # act: программу убили, следующий запуск открывает журнал
    with closing(Journal(db_path)):
        periods = read_periods(db_path)

    # assert
    assert periods == [("sitting", 0, 600, "crash")]


def test_crash_while_away_ends_absence_at_last_recorded_minute(
    journal: Journal, db_path: Path
) -> None:
    # arrange: уход в 600 подтверждён в 780
    desk = Desk(journal, Settings(camera_after_min=2, confirm_min=1))
    desk.type_until(600)
    desk.be_still_until(1075, camera=EMPTY)

    # act: программу убили, следующий запуск открывает журнал
    with closing(Journal(db_path)):
        periods = read_periods(db_path)

    # assert: отметка о работе программы пишется раз в минуту: последняя в 1020, следующая
    # была бы в 1080
    assert periods == [("sitting", 0, 600, "left"), ("away", 600, 1020, "crash")]


def test_journal_failure_is_visible_and_does_not_stop_tracking(
    journal: Journal, db_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # arrange
    desk = Desk(journal, Settings())
    desk.type_until(600)

    # act
    with broken_journal(db_path):
        desk.type_until(900)
        during_failure = desk.view.status
    desk.type_until(905)
    after_failure = desk.view.status

    # assert: в логе одна ошибка, хотя журнал недоступен на каждом из 60 опросов
    assert (during_failure.minutes, during_failure.fault) == (15, True)
    assert after_failure.fault is False
    assert [record.levelno for record in caplog.records] == [logging.ERROR]


def test_periods_missed_during_journal_failure_are_written_in_order_after_it(
    journal: Journal, db_path: Path
) -> None:
    # arrange
    desk = Desk(journal, Settings(camera_after_min=2, confirm_min=1))
    desk.type_until(600)

    # act: во время сбоя человек ушёл и вернулся
    with broken_journal(db_path):
        desk.be_still_until(1000, camera=EMPTY)
        desk.type_until(1500)
    desk.type_until(1505)

    # assert
    assert read_periods(db_path) == [
        ("sitting", 0, 600, "left"),
        ("away", 600, 1005, "returned"),
        ("sitting", 1005, None, None),
    ]


def test_period_missed_during_journal_failure_keeps_limit_in_force_when_it_ended(
    journal: Journal, db_path: Path
) -> None:
    # arrange
    desk = Desk(journal, Settings(limit_min=30, camera_after_min=2, confirm_min=1))
    desk.type_until(600)

    # act: во время сбоя человек ушёл при пороге 30 минут, и только потом порог сменили на 45
    with broken_journal(db_path):
        desk.be_still_until(1000, camera=EMPTY)
        desk.controller.apply_settings(Settings(limit_min=45, camera_after_min=2, confirm_min=1))
    desk.be_still_until(1005, camera=EMPTY)

    # assert
    assert read(
        db_path, "SELECT started_at, ended_at, limit_s FROM periods WHERE ended_at IS NOT NULL"
    ) == [(0, 600, 30 * 60)]


def test_reaction_to_reminder_shown_during_journal_failure_is_not_lost(
    journal: Journal, db_path: Path
) -> None:
    # arrange
    desk = Desk(journal, Settings(limit_min=30, camera_after_min=2, confirm_min=1, mode=Mode.HARD))
    desk.type_until(1700)

    # act: во время сбоя открылось окно и человек ушёл; при открытом окне проверки начинаются
    # через 20 с без ввода вместо 2 минут, и уход подтверждён в 1880
    with broken_journal(db_path):
        desk.type_until(1800)
        desk.be_still_until(1880, camera=EMPTY)
    desk.be_still_until(1885, camera=EMPTY)

    # assert
    assert read(db_path, "SELECT at, sat_s, level, reaction FROM reminders") == [
        (1800, 1800, "fullscreen", "stood")
    ]


def test_long_journal_failure_does_not_pile_up_minutely_alive_marks(
    journal: Journal, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # arrange: вызовы alive сосчитаны, потому что в журнале каждая ежеминутная отметка о работе
    # программы затирает прежнюю и накопившиеся не видны
    alive = Mock(wraps=journal.alive)
    monkeypatch.setattr(journal, "alive", alive)
    desk = Desk(journal, Settings(camera_after_min=2, confirm_min=1))
    desk.type_until(600)

    # act: сбой длится почти час, за это время пришёл бы срок 56 отметок; потом первый опрос
    # после сбоя
    with broken_journal(db_path):
        desk.be_still_until(4000, camera=EMPTY)
    alive.reset_mock()
    desk.be_still_until(4005, camera=EMPTY)

    # assert: дописаны отметка, которая не удалась в 660, и сразу текущая. Пока человек сидит,
    # в отметке не время записи, а последнее подтверждение: здесь это ввод в 600
    assert alive.call_args_list == [call(600), call(4005)]


def test_day_total_stops_while_other_program_locks_journal_and_is_correct_after_unlock(
    journal: Journal, db_path: Path
) -> None:
    # arrange: в 780 подтвердится, что человек ушёл в 600
    desk = Desk(journal, Settings(camera_after_min=2, confirm_min=1))
    desk.type_until(600)
    desk.be_still_until(775, camera=EMPTY)

    # act: уход не записан, и по журналу человек всё ещё сидит
    with closing(sqlite3.connect(db_path, isolation_level=None)) as other:
        other.execute("BEGIN IMMEDIATE")
        desk.be_still_until(785, camera=EMPTY)
        locked = desk.view.status
        other.execute("ROLLBACK")
    desk.be_still_until(790, camera=EMPTY)
    unlocked = desk.view.status

    # assert: 775 — итог последнего опроса до блокировки
    assert (locked.state, locked.today_s, locked.fault) == (AWAY, 775, True)
    assert (unlocked.state, unlocked.today_s, unlocked.fault) == (AWAY, 600, False)


def test_quit_writes_periods_missed_during_journal_failure(journal: Journal, db_path: Path) -> None:
    # arrange: человек ушёл во время сбоя, опроса после сбоя ещё не было
    desk = Desk(journal, Settings(camera_after_min=2, confirm_min=1))
    desk.type_until(600)
    with broken_journal(db_path):
        desk.be_still_until(1000, camera=EMPTY)

    # act
    desk.controller.quit()

    # assert
    assert read_periods(db_path) == [("sitting", 0, 600, "left"), ("away", 600, 1000, "quit")]
