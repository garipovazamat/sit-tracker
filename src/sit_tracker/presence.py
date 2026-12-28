"""Присутствие человека за компьютером: состояния и границы периодов."""

import math
from dataclasses import dataclass
from enum import StrEnum

from sit_tracker.settings import Settings

_INPUT_TOLERANCE_S = 1
"""Насколько момент ввода должен быть позже известного, чтобы считаться новым вводом.

Момент ввода вычисляется как now - idle, а часы и время без ввода читаются не одновременно,
поэтому без ввода он дрожит между опросами на миллисекунды.
"""
_SLEEP_GAP_S = 60
"""Разрыв между опросами, после которого считается, что компьютер спал."""
_REMINDER_TRUST_S = 20
"""Сколько секунд верить, что человек на месте, когда он ничем себя не выдаёт, а предупреждение
наступило или его окно открыто; потом нужна проверка камерой."""
_FRESH_INPUT_S = 5
"""Сколько секунд после ввода человек наверняка смотрит на экран: это время между опросами."""
_CONFIRM_REPEATS = 3
"""Сколько ещё проверок после первого ответа «никого» подтверждают уход."""
_FAULT_GRACE_S = 15 * 60
"""Сколько неисправная камера считает человека сидящим после последнего подтверждения."""
_AWAY_CHECKS_S = 10 * 60
"""Сколько после решения об уходе камера ищет вернувшегося человека."""


class State(StrEnum):
    """Состояние человека."""

    SITTING = "sitting"
    AWAY = "away"
    PAUSED = "paused"


class Check(StrEnum):
    """Ответ проверки камерой."""

    PERSON = "person"
    """На кадре человек."""
    EMPTY = "empty"
    """На кадре никого."""
    BUSY = "busy"
    """Камеру держит другая программа."""
    UNAVAILABLE = "unavailable"
    """Камеры нет, она не отвечает или кадр слишком тёмный."""


class Reason(StrEnum):
    """Чем кончился период."""

    LEFT = "left"
    """Камера подтвердила уход."""
    RETURNED = "returned"
    """Человек вернулся: появился ввод."""
    RETURNED_CAMERA = "returned_camera"
    """Человек вернулся: его увидела камера."""
    SLEEP = "sleep"
    """Компьютер спал."""
    NO_INPUT = "no_input"
    """Ввода не было дольше предела."""
    CAMERA_FAULT = "camera_fault"
    """Камера неисправна, а присутствие долго ничем не подтверждалось."""
    PAUSE = "pause"
    """Началась пауза."""
    RESUME = "resume"
    """Пауза кончилась."""
    QUIT = "quit"
    """Программа закрыта."""
    CRASH = "crash"
    """Программа завершилась аварийно."""


@dataclass(frozen=True)
class Transition:
    """Смена состояния: конец прежнего периода и начало нового."""

    at: float
    """Секунды Unix, когда прежний период кончился и начался новый."""
    reason: Reason
    """Чем кончился прежний период."""
    to: State | None
    """Новое состояние; None — программа закрывается."""


class PresenceTracker:
    """Определяет по вводу и ответам камеры, сидит ли человек, и датирует смены состояния.

    Время приходит в аргументах: трекер не обращается к часам, камере и системе.
    """

    settings: Settings
    """Текущие настройки; их можно заменить на ходу."""
    window_open: bool
    """Открыто ли окно предупреждения."""
    state: State
    state_since: float
    """Начало текущего периода."""
    last_confirmed: float
    """Последнее подтверждение присутствия: ввод, человек на кадре или занятая камера."""
    fault: bool
    """Последняя проверка камерой не удалась."""
    paused_until: float | None
    """Конец паузы; None — до ручного продолжения."""

    _last_seen: float
    """Последний ввод или человек на кадре: занятая камера сюда не входит."""
    _last_input: float
    _last_tick: float
    _last_check: float | None
    """Ответ камеры после последнего ввода и последней смены состояния; None — его не было."""
    _empties: int
    """Сколько ответов «никого» подряд получено, пока человек сидит."""
    _changed_at: float
    """Когда принято решение о последней смене состояния."""
    _search_until: float
    """До какого момента камера ищет вернувшегося человека, пока он отсутствует."""

    def __init__(self, settings: Settings, now: float) -> None:
        """Начинает с периода сидения в момент now."""
        self.settings = settings
        self.window_open = False
        self.fault = False
        self._last_input = now
        self._last_tick = now
        self._enter(State.SITTING, at=now, now=now)

    @property
    def confirming(self) -> bool:
        """Идёт ли подтверждение ухода."""
        return self._empties > 0

    def tick(self, now: float, idle: float | None) -> list[Transition]:
        """Учитывает очередной опрос: idle — секунды без ввода, None — неизвестно.

        Разрыв между опросами длиннее минуты во время сидения считается сном компьютера:
        уход датируется последним подтверждением, а решение о нём — моментом now.
        """
        transitions: list[Transition] = []
        if self.state is State.SITTING and now - self._last_tick > _SLEEP_GAP_S:
            transitions.append(self._change(self.last_confirmed, Reason.SLEEP, State.AWAY, now))
        self._last_tick = now
        if idle is not None:
            transitions += self._take_input(now - idle, now)
        if self.paused_until is not None and now >= self.paused_until:
            transitions.append(self._end_expired_pause(now))
        if self.state is State.SITTING:
            transitions += self._apply_limits(now)
        return transitions

    def wants_camera(self, now: float) -> bool:
        """Пора ли проверить камерой по расписанию.

        Сидя: первая проверка после camera_after_min без ввода (при открытом окне
        предупреждения — через 20 с), следующие раз в camera_every_min; после ответа «никого»
        ещё три с шагом confirm_min / 3. Отсутствуя: раз в camera_every_min в течение
        10 минут после решения об уходе.
        """
        if self.state is State.SITTING:
            return now >= self._next_check_at()
        if self.state is State.AWAY:
            since = self._changed_at if self._last_check is None else self._last_check
            return since + self.settings.camera_every_min * 60 <= now <= self._search_until
        return False

    def needs_check_before_reminder(self, now: float) -> bool:
        """Нужна ли проверка камерой, прежде чем показать наступившее предупреждение.

        Нужна, если 20 секунд не было ни ввода, ни ответа камеры; ответ «проверить нельзя» тоже
        считается: повторять такую проверку сразу незачем.
        """
        if self.state is not State.SITTING or self.confirming or self.window_open:
            return False
        known_at = self.last_confirmed if self._last_check is None else self._last_check
        return now - known_at > _REMINDER_TRUST_S

    def camera_result(self, now: float, check: Check, requested_at: float) -> list[Transition]:
        """Учитывает ответ проверки камерой, начатой в requested_at.

        Ответ на проверку, начатую до последнего ввода или до последней смены состояния,
        отбрасывается: он описывает уже неверную картину.
        """
        if requested_at < max(self._last_input, self._changed_at):
            return []
        self.fault = check is Check.UNAVAILABLE
        self._last_check = now
        if self.state is State.SITTING:
            return self._take_sitting_check(check, now)
        if self.state is State.AWAY and check is Check.PERSON:
            return [self._change(now, Reason.RETURNED_CAMERA, State.SITTING, now)]
        return []

    def pause(self, now: float, until: float | None) -> list[Transition]:
        """Начинает паузу до until; None — до ручного продолжения."""
        transition = self._change(now, Reason.PAUSE, State.PAUSED, now)
        self.paused_until = until
        return [transition]

    def resume(self, now: float) -> list[Transition]:
        """Заканчивает паузу по команде человека; вне паузы ничего не делает."""
        if self.state is not State.PAUSED:
            return []
        # Команду дал человек за компьютером, даже если опрос ещё не увидел его ввод.
        return [self._change(now, Reason.RESUME, State.SITTING, now)]

    def stop(self, now: float) -> list[Transition]:
        """Закрывает текущий период при выходе из программы."""
        return [Transition(now, Reason.QUIT, None)]

    def has_fresh_input(self, now: float) -> bool:
        """Двигал ли человек мышью или печатал только что."""
        return now - self._last_input <= _FRESH_INPUT_S

    def sitting_seconds(self, now: float) -> float:
        """Сколько секунд длится текущее сидение; 0, если человек не сидит."""
        if self.state is not State.SITTING:
            return 0.0
        return now - self.state_since

    def _take_input(self, moment: float, now: float) -> list[Transition]:
        """Учитывает ввод в момент moment, если он заметно новее уже известного."""
        if moment <= self._last_input + _INPUT_TOLERANCE_S:
            return []
        self._last_input = moment
        if self.state is State.SITTING:
            self.last_confirmed = max(self.last_confirmed, moment)
            self._last_seen = max(self._last_seen, moment)
            self._empties = 0
            self._last_check = None
            return []
        # Ввод до решения об уходе — устаревшее время без ввода, например сразу после сна.
        if self.state is State.AWAY and moment > self._changed_at:
            return [self._change(moment, Reason.RETURNED, State.SITTING, now)]
        return []

    def _end_expired_pause(self, now: float) -> Transition:
        """Заканчивает паузу, срок которой вышел: человек сидит, если ввод был недавно."""
        recent = now - self._last_input < self.settings.camera_after_min * 60
        return self._change(now, Reason.RESUME, State.SITTING if recent else State.AWAY, now)

    def _next_check_at(self) -> float:
        """Срок следующей проверки по расписанию, пока человек сидит."""
        delay = _REMINDER_TRUST_S if self.window_open else self.settings.camera_after_min * 60
        first = max(self._last_input, self.state_since) + delay
        if self._last_check is None:
            return first
        if self._empties:
            return self._last_check + self.settings.confirm_min * 60 / _CONFIRM_REPEATS
        following = self._last_check + self.settings.camera_every_min * 60
        # Удачная проверка перед предупреждением не приближает обычные. После неудачной ждать их
        # нельзя: без подтверждений человек скоро будет считаться ушедшим.
        return following if self.fault else max(first, following)

    def _apply_limits(self, now: float) -> list[Transition]:
        """Переводит в отсутствие по сроку неисправной камеры или по пределу без ввода."""
        # После нового ввода камеру ещё не спрашивали: прежний отказ об отсутствии не говорит.
        failed_since_input = self.fault and self._last_check is not None
        if failed_since_input and now - self.last_confirmed >= _FAULT_GRACE_S:
            return [self._change(self.last_confirmed, Reason.CAMERA_FAULT, State.AWAY, now)]
        quiet_since = max(self._last_input, self.state_since)
        if now - quiet_since >= self.settings.no_input_limit_min * 60:
            # Сидение засчитано, только пока человека видела камера: занятой камерой
            # могла быть забытая вкладка.
            transition = self._change(self._last_seen, Reason.NO_INPUT, State.AWAY, now)
            # Так долго без касания камера могла принимать за человека куртку на кресле:
            # вернувшегося после этого определяет только ввод.
            self._search_until = -math.inf
            return [transition]
        return []

    def _take_sitting_check(self, check: Check, now: float) -> list[Transition]:
        """Учитывает ответ камеры, пока человек сидит."""
        match check:
            case Check.PERSON:
                self.last_confirmed = self._last_seen = now
                self._empties = 0
            case Check.BUSY:
                self.last_confirmed = now
                self._empties = 0
            case Check.EMPTY:
                self._empties += 1
                if self._empties > _CONFIRM_REPEATS:
                    return [self._change(self.last_confirmed, Reason.LEFT, State.AWAY, now)]
            case Check.UNAVAILABLE:
                self._empties = 0
        return []

    def _change(self, at: float, reason: Reason, to: State, now: float) -> Transition:
        """Входит в состояние to и возвращает смену с причиной reason."""
        self._enter(to, at=at, now=now)
        return Transition(at, reason, to)

    def _enter(self, state: State, at: float, now: float) -> None:
        """Начинает период состояния state с момента at по решению, принятому в now."""
        self.state = state
        self.state_since = at
        self.paused_until = None
        self._changed_at = now
        self._search_until = now + _AWAY_CHECKS_S
        self._last_check = None
        self._empties = 0
        if state is State.SITTING:
            self.last_confirmed = self._last_seen = at
