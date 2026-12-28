"""Окно вечернего вопроса о самочувствии."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QDialog


class WellbeingWindow(QDialog):
    """Вечерний вопрос: оценки боли в спине, шее и голове от 0 до 10."""

    answered = Signal(int, int, int)
    """Спина, шея, голова."""

    def __init__(self) -> None:
        raise NotImplementedError
