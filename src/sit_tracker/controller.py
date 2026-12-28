"""Контроллер: соединяет часы, ввод, камеру, правила и журнал с интерфейсом."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from functools import partial
from typing import Protocol
from zoneinfo import ZoneInfo

from sit_tracker.camera import CheckResult
from sit_tracker.journal import DayRecords, DayTotals, Journal
from sit_tracker.journal_guard import JournalGuard
from sit_tracker.presence import Check, PresenceTracker, State, Transition
from sit_tracker.reminders import Level, ReminderPolicy, evening_due
from sit_tracker.settings import Mode, Settings, changed
from sit_tracker.system import Clock

log = logging.getLogger(__name__)

_HUNG_AFTER_POLLS = 3
"""Через сколько опросов без ответа проверка камерой считается зависшей: это 15 секунд.

Считаются опросы, а не время: сон компьютера посреди проверки — не зависание.
"""
_IDLE_UNKNOWN_FAULT_S = 60
"""Сколько секунд время без ввода может быть неизвестно, прежде чем это станет неисправностью."""
_ALIVE_EVERY_S = 60
"""Как часто запоминать момент, которым закроется период после аварийного завершения."""


@dataclass(frozen=True)
class Status:
    """Состояние программы для иконки и меню."""

    state: State
    minutes: int
    """Полные минуты непрерывного сидения; 0, если человек не сидит."""
    limit_min: float
    fault: bool
    """Что-то не работает: камера, время без ввода или журнал."""
    today_s: float
    """Секунды сидения за местный день."""
    stood: int
    """Сколько раз человек вставал за местный день."""
    mode: Mode
    paused_until: float | None
    """Конец паузы; None — паузы нет или она до ручного продолжения."""
    wellbeing_unanswered: bool = False
    """Сегодняшний вечерний вопрос задан, а ответа на него нет."""


class View(Protocol):
    """Интерфейс программы."""

    def show_status(self, s: Status) -> None:
        """Обновляет иконку и меню."""

    def notify(self, minutes: int, sound: bool) -> None:
        """Показывает уведомление о сидении длиной minutes вместо прежнего."""

    def open_window(self, minutes: int, fullscreen: bool) -> None:
        """Открывает окно предупреждения о сидении длиной minutes."""

    def close_window(self) -> None:
        """Закрывает окно предупреждения."""

    def ask_wellbeing(self, sound: bool) -> None:
        """Предлагает ответить на вечерний вопрос."""


@dataclass
class _RunningCheck:
    """Проверка камерой, ответа на которую ещё нет."""

    started_at: float
    polls: int = 0
    """Сколько опросов прошло без ответа."""

    @property
    def hung(self) -> bool:
        return self.polls >= _HUNG_AFTER_POLLS


class _Reminder:
    """Запись о предупреждении в журнале.

    Номер записи известен только после write, а при сбое журнала write откладывается.
    """

    _id: int

    def __init__(self, journal: Journal) -> None:
        self._journal = journal

    def write(self, at: float, sat_s: float, limit_s: float, mode: Mode, level: Level) -> None:
        self._id = self._journal.add_reminder(at, sat_s, limit_s, mode, level)

    def write_reaction(self, reaction: str) -> None:
        self._journal.set_reaction(self._id, reaction)


class Controller:
    """Следит за сидением и показывает в интерфейсе состояние, предупреждения и вечерний вопрос.

    Все методы и ответ проверки камерой вызываются в одном потоке.
    """

    settings: Settings
    """Действующие настройки; меняет их apply_settings."""

    def __init__(
        self,
        settings: Settings,
        journal: Journal,
        view: View,
        clock: Clock,
        idle: Callable[[], float | None],
        start_check: Callable[[Callable[[CheckResult], None]], None],
        in_call: Callable[[], bool],
        tz: ZoneInfo,
    ) -> None:
        """Начинает период сидения.

        idle — секунды без ввода, None — неизвестно; in_call — занята ли камера или микрофон
        другой программой. start_check(done) начинает проверку камерой и возвращается, не
        дожидаясь её; done с ответом вызывается один раз в том же потоке, что и step, можно
        прямо из start_check. Журнал закрывает тот, кто его открыл.
        """
        self.settings = settings
        self._journal = journal
        self._view = view
        self._clock = clock
        self._idle = idle
        self._start_check = start_check
        self._in_call = in_call
        self._tz = tz

        now = clock.now()
        self._tracker = PresenceTracker(settings, now)
        self._policy = ReminderPolicy(settings)
        self._reminder: _Reminder | None = None
        """Последнее предупреждение текущего сидения, пока на него нет реакции."""
        self._check: _RunningCheck | None = None
        self._idle_unknown_since: float | None = None
        self._alive_at = now
        """Когда в последний раз записан момент работы программы."""

        self._guard = JournalGuard()
        self._last_asked = self._guard.read(None, journal.last_asked)
        self._answered = (
            self._last_asked is not None
            and self._guard.read(None, journal.wellbeing_answer, self._last_asked) is not None
        )
        """Есть ли ответ на последний вечерний вопрос."""
        self._totals = DayTotals(sat_s=0, stood=0)
        self._guard.write(journal.start, now, self._limit_s)
        self._guard.write(journal.log_settings, now, changed(None, settings))

    def step(self) -> None:
        """Опрашивает ввод и делает всё, чему пришло время; вызывается каждые 5 секунд."""
        self._guard.retry()
        now = self._observe()
        self._use_camera(now)
        self._record_alive(now)
        self._refresh_view(now)

    def snooze(self) -> None:
        """Откладывает предупреждение, окно которого открыто."""
        now = self._observe()
        if not self._tracker.window_open:
            return
        self._policy.snooze(self._tracker.sitting_seconds(now))
        self._record_reaction("snoozed")
        self._close_window()

    def pause(self, minutes: int | None) -> None:
        """Прекращает следить на minutes минут; None — до resume."""
        now = self._observe()
        until = None if minutes is None else now + minutes * 60
        self._change_state(self._tracker.pause(now, until))
        self._refresh_view(now)

    def resume(self) -> None:
        """Заканчивает паузу."""
        now = self._observe()
        self._change_state(self._tracker.resume(now))
        self._refresh_view(now)

    def apply_settings(self, s: Settings) -> None:
        """Заменяет настройки; в файл их записывает вызывающий."""
        now = self._observe()
        self._guard.write(self._journal.log_settings, now, changed(self.settings, s))
        self.settings = self._tracker.settings = s
        self._policy.update(s, self._tracker.sitting_seconds(now))
        # Окно показано по прежним настройкам; по новым предупреждение придёт в свой срок.
        self._close_window()
        self._refresh_view(now)

    def save_wellbeing(self, back: int, neck: int, head: int) -> None:
        """Записывает ответ за тот день, когда был задан последний вечерний вопрос."""
        assert self._last_asked is not None, "ответ приходит только после вопроса"
        now = self._observe()
        self._guard.write(self._journal.set_wellbeing, self._last_asked, back, neck, head, now)
        self._answered = True
        self._refresh_view(now)

    def today(self) -> date:
        """Сегодняшний местный день."""
        return self._local_time(self._clock.now()).date()

    def read_day(self, day: date) -> DayRecords | None:
        """Записи журнала за местный день; None — журнал недоступен или отстаёт."""
        return self._guard.read(
            None, self._journal.day_records, day, self._tz, self._clock.now(), self._limit_s
        )

    def quit(self) -> None:
        """Заканчивает текущий период перед выходом из программы."""
        now = self._observe()
        self._change_state(self._tracker.stop(now))
        self._guard.retry()
        if self._guard.behind:
            log.error("Журнал недоступен до самого выхода, последние записи потеряны")

    @property
    def _limit_s(self) -> float:
        return self.settings.limit_min * 60

    def _observe(self) -> float:
        """Опрашивает ввод и возвращает текущий момент.

        С этого начинаются и команды, и ответ камеры: после сна компьютера они могут прийти
        раньше step, и тогда сон засчитался бы как сидение.
        """
        now = self._clock.now()
        idle = self._idle()
        if idle is not None:
            self._idle_unknown_since = None
        elif self._idle_unknown_since is None:
            log.warning("Время без ввода неизвестно")
            self._idle_unknown_since = now
        self._change_state(self._tracker.tick(now, idle))
        return now

    def _change_state(self, transitions: list[Transition]) -> None:
        """Записывает смены состояния; вместе с сидением кончаются и его предупреждения."""
        for transition in transitions:
            self._guard.write(self._journal.apply, transition, self._limit_s)
            if transition.to is State.AWAY:
                self._record_reaction("stood")
            self._reminder = None
            self._policy.reset()
            self._close_window()

    def _use_camera(self, now: float) -> None:
        """Начинает проверку камерой, если она нужна; идёт не больше одной проверки."""
        check = self._check
        if check is not None:
            check.polls += 1
            if check.polls == _HUNG_AFTER_POLLS:
                log.warning("Камера не отвечает")
                self._guard.write(
                    self._journal.add_check,
                    check.started_at,
                    Check.UNAVAILABLE,
                    confidence=None,
                    seconds=now - check.started_at,
                )
        if not (self._tracker.wants_camera(now) or self._reminder_needs_check(now)):
            return
        if check is None:
            self._check = _RunningCheck(now)
            self._start_check(partial(self._take_answer, self._check))
        elif check.hung:
            self._change_state(
                self._tracker.camera_result(now, Check.UNAVAILABLE, requested_at=now)
            )

    def _take_answer(self, check: _RunningCheck, result: CheckResult) -> None:
        """Учитывает ответ проверки камерой; ответ зависшей проверки только освобождает камеру."""
        self._check = None
        if check.hung:
            return
        self._guard.write(
            self._journal.add_check,
            check.started_at,
            result.check,
            result.confidence,
            result.seconds,
        )
        now = self._observe()
        self._change_state(self._tracker.camera_result(now, result.check, check.started_at))
        self._refresh_view(now)

    def _refresh_view(self, now: float) -> None:
        """Показывает состояние, а если пора — предупреждение и вечерний вопрос."""
        present = self._tracker.state is State.SITTING and not self._tracker.confirming
        if present and not self._tracker.window_open and not self._reminder_needs_check(now):
            self._remind(now)
        self._ask_evening(now, present)
        self._show_status(now)

    def _reminder_needs_check(self, now: float) -> bool:
        """Ждёт ли наступившее предупреждение проверки камерой."""
        sat_s = self._tracker.sitting_seconds(now)
        return self._policy.is_due(sat_s) and self._tracker.needs_check_before_reminder(now)

    def _remind(self, now: float) -> None:
        """Предупреждает о долгом сидении, если предупреждение наступило."""
        sat_s = self._tracker.sitting_seconds(now)
        level = self._policy.due(sat_s)
        if level is None:
            return
        if level is not Level.NOTIFY and self._in_call():
            level = Level.NOTIFY
        self._reminder = _Reminder(self._journal)
        self._guard.write(
            self._reminder.write,
            at=now,
            sat_s=sat_s,
            limit_s=self._limit_s,
            mode=self.settings.mode,
            level=level,
        )
        minutes = int(sat_s // 60)
        match level:
            case Level.NOTIFY | Level.SOUND:
                self._view.notify(minutes, sound=level is Level.SOUND)
            case Level.WINDOW | Level.FULLSCREEN:
                self._tracker.window_open = True
                self._view.open_window(minutes, fullscreen=level is Level.FULLSCREEN)

    def _ask_evening(self, now: float, present: bool) -> None:
        """Задаёт вечерний вопрос, если пора."""
        local = self._local_time(now)
        # Уведомление висит несколько секунд: кто только читает, может его не заметить.
        attentive = present and self._tracker.has_fresh_input(now)
        if evening_due(self.settings, local, attentive, self._last_asked):
            self._last_asked = local.date()
            self._answered = False
            self._guard.write(self._journal.mark_asked, self._last_asked)
            self._view.ask_wellbeing(sound=self.settings.sound_enabled and not self._in_call())

    def _show_status(self, now: float) -> None:
        today = self._local_time(now).date()
        self._totals = self._guard.read(
            self._totals, self._journal.day_totals, today, self._tz, now
        )
        self._view.show_status(
            Status(
                state=self._tracker.state,
                minutes=int(self._tracker.sitting_seconds(now) // 60),
                limit_min=self.settings.limit_min,
                fault=self._has_fault(now),
                today_s=self._totals.sat_s,
                stood=self._totals.stood,
                mode=self.settings.mode,
                paused_until=self._tracker.paused_until,
                wellbeing_unanswered=(
                    self.settings.evening_enabled
                    and self._last_asked == today
                    and not self._answered
                ),
            )
        )

    def _has_fault(self, now: float) -> bool:
        camera_hung = self._check is not None and self._check.hung
        idle_unknown = (
            self._idle_unknown_since is not None
            and now - self._idle_unknown_since >= _IDLE_UNKNOWN_FAULT_S
        )
        return self._tracker.fault or camera_hung or idle_unknown or self._guard.failing

    def _close_window(self) -> None:
        if self._tracker.window_open:
            self._tracker.window_open = False
            self._view.close_window()

    def _record_alive(self, now: float) -> None:
        """Раз в минуту записывает момент, до которого текущий период подтверждён."""
        # Пока журнал отстаёт, этот момент не копится: нужен только последний.
        if self._guard.behind or now - self._alive_at < _ALIVE_EVERY_S:
            return
        self._alive_at = now
        sitting = self._tracker.state is State.SITTING
        self._guard.write(self._journal.alive, self._tracker.last_confirmed if sitting else now)

    def _record_reaction(self, reaction: str) -> None:
        """Записывает реакцию на последнее предупреждение, если её ещё не было."""
        if self._reminder is not None:
            self._guard.write(self._reminder.write_reaction, reaction)
            self._reminder = None

    def _local_time(self, now: float) -> datetime:
        return datetime.fromtimestamp(now, self._tz)
