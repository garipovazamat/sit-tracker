"""Окно вечернего вопроса о самочувствии."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QLabel,
    QSlider,
    QVBoxLayout,
)

_WORST = 10
"""Наибольшая оценка: болит очень сильно."""


class WellbeingWindow(QDialog):
    """Вечерний вопрос: оценки боли в спине, шее и голове от 0 до 10."""

    answered = Signal(int, int, int)
    """Спина, шея, голова."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Как вы себя чувствуете?")
        scales = QGridLayout()
        scales.addWidget(QLabel("не болит"), 0, 1)
        scales.addWidget(QLabel("болит очень сильно"), 0, 2, Qt.AlignmentFlag.AlignRight)
        self._back = self._add_scale(scales, "Спина")
        self._neck = self._add_scale(scales, "Шея")
        self._head = self._add_scale(scales, "Голова")
        buttons = QDialogButtonBox()
        buttons.addButton("Сохранить", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Пропустить", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._answer)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(scales)
        layout.addWidget(buttons)

    def _add_scale(self, scales: QGridLayout, name: str) -> QSlider:
        """Добавляет строку: название, ползунок и выбранное число."""
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(0, _WORST)
        slider.setPageStep(1)
        slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        slider.setMinimumWidth(320)
        label = QLabel(name)
        label.setBuddy(slider)
        number = QLabel("0")
        number.setMinimumWidth(number.fontMetrics().horizontalAdvance(str(_WORST)))
        slider.valueChanged.connect(number.setNum)
        row = scales.rowCount()
        scales.addWidget(label, row, 0)
        scales.addWidget(slider, row, 1, 1, 2)
        scales.addWidget(number, row, 3)
        return slider

    def _answer(self) -> None:
        self.answered.emit(self._back.value(), self._neck.value(), self._head.value())
        self.accept()
