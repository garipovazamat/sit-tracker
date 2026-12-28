"""Когда и чем предупреждать о долгом сидении; когда задать вечерний вопрос."""

from datetime import date, datetime, time
from enum import StrEnum

from sit_tracker.settings import Mode, Settings


class Level(StrEnum):
    """Чем предупредить."""

    NOTIFY = "notify"
    """Тихое уведомление."""
    SOUND = "sound"
    """Уведомление со звуком."""
    WINDOW = "window"
    """Окно поверх всех окон."""
    FULLSCREEN = "fullscreen"
    """Окно на весь экран на каждом мониторе."""


_ESCALATION = (Level.NOTIFY, Level.SOUND, Level.WINDOW)
"""Уровни предупреждений по порядку в режиме «По нарастающей»; дальше повторяется последний."""


class ReminderPolicy:
    """Расписание предупреждений в пределах одного периода сидения.

    Первое предупреждение — при limit_min минутах сидения, следующее — через repeat_min после
    предыдущего или после откладывания. Уровень зависит от номера предупреждения, режима и
    того, включён ли звук.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._given = 0
        """Сколько предупреждений выдано за период сидения."""
        self._repeat_from: float | None = None
        """Секунды сидения при последнем предупреждении или откладывании; None — их не было."""

    def is_due(self, sat: float) -> bool:
        """Наступило ли предупреждение при sat секундах сидения."""
        if self._repeat_from is None:
            return sat >= self._settings.limit_min * 60
        return sat >= self._repeat_from + self._settings.repeat_min * 60

    def due(self, sat: float) -> Level | None:
        """Уровень предупреждения, если при sat секундах сидения оно наступило, иначе None.

        Наступившее предупреждение считается выданным.
        """
        if not self.is_due(sat):
            return None
        self._given += 1
        self._repeat_from = sat
        return self._level()

    def snooze(self, sat: float) -> None:
        """Откладывает следующее предупреждение на repeat_min от sat."""
        self._repeat_from = sat

    def update(self, settings: Settings, sat: float) -> None:
        """Применяет новые настройки, когда человек сидит sat секунд.

        Порог выше sat начинает расписание заново; новые режим и повтор действуют сразу.
        """
        self._settings = settings
        if settings.limit_min * 60 > sat:
            self.reset()

    def reset(self) -> None:
        """Начинает расписание заново для нового периода сидения."""
        self._given = 0
        self._repeat_from = None

    def _level(self) -> Level:
        match self._settings.mode:
            case Mode.SOFT:
                level = Level.SOUND
            case Mode.ESCALATING:
                level = _ESCALATION[min(self._given, len(_ESCALATION)) - 1]
            case Mode.HARD:
                level = Level.FULLSCREEN
        if level is Level.SOUND and not self._settings.sound_enabled:
            return Level.NOTIFY
        return level


def evening_due(
    settings: Settings, now_local: datetime, sitting: bool, last_asked: date | None
) -> bool:
    """Пора ли задать вечерний вопрос о самочувствии.

    Пора, если вопрос включён, человек сидит, местное время не раньше evening_time и сегодня
    вопрос ещё не задавали.
    """
    return (
        settings.evening_enabled
        and sitting
        and last_asked != now_local.date()
        and now_local.time() >= time.fromisoformat(settings.evening_time)
    )
