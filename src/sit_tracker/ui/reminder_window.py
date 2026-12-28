"""Окно предупреждения о долгом сидении."""

from PySide6.QtCore import QObject, Signal


class ReminderWindow(QObject):
    """Предупреждение поверх всех окон, которое не забирает фокус у программы, где работает человек.

    Предупреждение на весь экран закрывает каждый монитор, в том числе подключённый позже.
    """

    snoozed = Signal()
    """Человек отложил предупреждение: нажал кнопку или закрыл окно; к этому моменту оно закрыто."""

    def open(self, minutes: int, fullscreen: bool, repeat_min: float) -> None:
        """Предупреждает о сидении длиной minutes; отложить можно на repeat_min минут."""
        raise NotImplementedError

    def close(self) -> None:
        """Убирает предупреждение, если оно открыто."""
        raise NotImplementedError
