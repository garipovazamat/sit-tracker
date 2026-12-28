"""Журнал: периоды, предупреждения, проверки камерой, самочувствие и история настроек в SQLite."""

from dataclasses import dataclass
from datetime import date, tzinfo
from pathlib import Path

from sit_tracker.presence import Reason, State, Transition


class SchemaTooNewError(Exception):
    """Базу создала более новая версия программы."""


@dataclass(frozen=True)
class FinishedPeriod:
    """Закрытый период; моменты в секундах Unix."""

    kind: State
    started_at: float
    ended_at: float
    end_reason: Reason
    limit_s: float
    """Порог предупреждения в секундах на момент конца периода; после сбоя — на момент начала."""


@dataclass(frozen=True)
class WellbeingAnswer:
    """Ответ на вечерний вопрос: 0 — не болит, 10 — болит очень сильно."""

    day: date
    back: int
    neck: int
    head: int


class Journal:
    """Журнал в одном файле SQLite, который другие программы могут читать во время записи.

    Каждая запись сохраняется сразу. Моменты — секунды Unix.
    """

    def __init__(self, path: Path) -> None:
        """Открывает журнал или создаёт новый и закрывает период, прерванный сбоем программы.

        Базу более новой версии не меняет: SchemaTooNewError.
        """

    def start(self, at: float, limit_s: float) -> None:
        """Начинает первый после запуска программы период: человек сидит."""
        raise NotImplementedError

    def apply(self, t: Transition, limit_s: float) -> None:
        """Закрывает текущий период и начинает следующий; limit_s — порог, действующий при смене.

        Период нулевой длины исчезает бесследно: если до и после него состояние одно и то же,
        прежний период продолжается.
        """
        raise NotImplementedError

    def alive(self, at: float) -> None:
        """Запоминает момент, которым закроется текущий период, если программа завершится сбоем."""
        raise NotImplementedError

    def add_reminder(self, at: float, sat_s: float, limit_s: float, mode: str, level: str) -> int:
        """Записывает предупреждение и возвращает его номер."""
        raise NotImplementedError

    def set_reaction(self, reminder_id: int, reaction: str) -> None:
        """Записывает реакцию на предупреждение: snoozed — отложил, stood — встал."""
        raise NotImplementedError

    def add_check(self, at: float, result: str, confidence: float | None, seconds: float) -> None:
        """Записывает проверку камерой, которая длилась seconds."""
        raise NotImplementedError

    def log_settings(self, at: float, values: dict[str, str]) -> None:
        """Записывает новые значения настроек."""
        raise NotImplementedError

    def set_wellbeing(self, day: date, back: int, neck: int, head: int, at: float) -> None:
        """Записывает ответ на вечерний вопрос вместо прежнего ответа за этот день."""
        raise NotImplementedError

    def last_asked(self) -> date | None:
        """День, когда вечерний вопрос задавали в последний раз; None — ещё не задавали."""
        raise NotImplementedError

    def mark_asked(self, day: date) -> None:
        """Запоминает день, когда задан вечерний вопрос."""
        raise NotImplementedError

    def day_totals(self, day: date, tz: tzinfo, now: float) -> tuple[float, int]:
        """Секунды сидения за местный день и сколько раз человек в этот день вставал.

        Незакрытое сидение считается до момента now.
        """
        raise NotImplementedError

    def finished_periods(self) -> list[FinishedPeriod]:
        """Все закрытые периоды по порядку."""
        raise NotImplementedError

    def wellbeing_answers(self) -> list[WellbeingAnswer]:
        """Все ответы на вечерний вопрос по дням."""
        raise NotImplementedError

    def close(self) -> None:
        """Закрывает файл журнала; текущий период остаётся незакрытым."""
