"""Уведомления рабочего стола."""

from PySide6.QtCore import QObject, Signal


class Notifier(QObject):
    """Показывает уведомления программой notify-send; её сбой попадает только в лог."""

    clicked = Signal(str)
    """Нажато уведомление с действием; значение — его key."""

    def send(
        self,
        key: str,
        title: str,
        body: str,
        sound: bool = False,
        action: str | None = None,
    ) -> None:
        """Показывает уведомление вместо прежнего с тем же key.

        action — подпись кнопки; с ней уведомление ждёт нажатия.
        """
        raise NotImplementedError
