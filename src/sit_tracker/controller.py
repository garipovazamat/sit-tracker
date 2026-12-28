"""Контроллер: соединяет часы, ввод, камеру, правила и журнал с интерфейсом."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol
from zoneinfo import ZoneInfo

from sit_tracker.camera import CheckResult
from sit_tracker.journal import Journal
from sit_tracker.presence import State
from sit_tracker.settings import Mode, Settings
from sit_tracker.system import Clock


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

    def ask_wellbeing(self) -> None:
        """Предлагает ответить на вечерний вопрос."""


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
        raise NotImplementedError

    def step(self) -> None:
        """Опрашивает ввод и делает всё, чему пришло время; вызывается каждые 5 секунд."""
        raise NotImplementedError

    def snooze(self) -> None:
        """Откладывает предупреждение, окно которого открыто."""
        raise NotImplementedError

    def pause(self, minutes: int | None) -> None:
        """Прекращает следить на minutes минут; None — до resume."""
        raise NotImplementedError

    def resume(self) -> None:
        """Заканчивает паузу."""
        raise NotImplementedError

    def apply_settings(self, s: Settings) -> None:
        """Заменяет настройки; в файл их записывает вызывающий."""
        raise NotImplementedError

    def save_wellbeing(self, back: int, neck: int, head: int) -> None:
        """Записывает ответ за тот день, когда был задан последний вечерний вопрос."""
        raise NotImplementedError

    def quit(self) -> None:
        """Заканчивает текущий период перед выходом из программы."""
        raise NotImplementedError
