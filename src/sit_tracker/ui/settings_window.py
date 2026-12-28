"""Окно настроек с проверкой камеры."""

from dataclasses import replace
from typing import Any

from cv2.typing import MatLike
from PySide6.QtCore import QLocale, Qt, QTime, Signal
from PySide6.QtGui import QImage, QPixmap, QValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QTimeEdit,
    QVBoxLayout,
)

from sit_tracker.camera import Camera, CheckResult
from sit_tracker.presence import Check
from sit_tracker.settings import RANGES, Mode, Settings
from sit_tracker.ui.texts import APP_NAME, MODE_NAMES, number_text

_DURATION_LABELS = {
    "limit_min": "Предупреждать после",
    "repeat_min": "Повторять каждые",
    "camera_after_min": "Проверять камерой после бездействия",
    "camera_every_min": "Повторять проверку камерой каждые",
    "confirm_min": "Подтверждать уход в течение",
    "no_input_limit_min": "Считать ушедшим без ввода через",
}

_CHECK_ANSWERS = {
    Check.PERSON: "Вижу человека",
    Check.EMPTY: "Никого не вижу",
    Check.BUSY: "Камера занята другой программой",
    Check.UNAVAILABLE: "Камера недоступна или слишком темно",
}

_FRAME_WIDTH = 320
"""Ширина кадра в окне."""


class SettingsWindow(QDialog):
    """Окно настроек; значения, которые человек не менял, сохраняются без потери точности."""

    saved = Signal(Settings)
    test_camera = Signal(object)
    """Просьба проверить камеру с этим именем; None — первую рабочую. Ответ ждут в show_check."""

    def __init__(self, settings: Settings, cameras: list[Camera]) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NAME}: настройки")
        self._settings = settings
        self._form = QFormLayout()
        self._durations = {name: _MinutesBox(*RANGES[name]) for name in _DURATION_LABELS}
        for name, box in self._durations.items():
            box.setValue(getattr(settings, name))
            self._form.addRow(_DURATION_LABELS[name], box)
        self._mode = QComboBox()
        for mode, mode_name in MODE_NAMES.items():
            self._mode.addItem(mode_name, mode)
        self._mode.setCurrentText(MODE_NAMES[settings.mode])
        self._form.addRow("Режим предупреждений", self._mode)
        self._camera = _create_camera_list(settings.camera, cameras)
        self._form.addRow("Камера", self._camera)

        self._check_button = QPushButton("Проверить камеру")
        self._check_button.setAutoDefault(False)
        self._check_button.clicked.connect(self._ask_check)
        self._answer = QLabel()
        self._frame = QLabel()
        self._frame.setObjectName("frame")
        self.finished.connect(self._frame.clear)
        self._form.addRow("", self._check_button)
        self._form.addRow("", self._answer)
        self._form.addRow("", self._frame)
        self._show_answer("", QPixmap())

        self._evening_enabled = QCheckBox("включён")
        self._evening_time = QTimeEdit(QTime.fromString(settings.evening_time, "HH:mm"))
        self._evening_time.setDisplayFormat("HH:mm")
        self._evening_time.setEnabled(settings.evening_enabled)
        self._evening_enabled.setChecked(settings.evening_enabled)
        self._evening_enabled.toggled.connect(self._evening_time.setEnabled)
        evening = QHBoxLayout()
        evening.addWidget(self._evening_enabled)
        evening.addWidget(self._evening_time)
        evening.addStretch()
        self._form.addRow("Вечерний вопрос", evening)

        buttons = QDialogButtonBox()
        buttons.addButton("Сохранить", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Отмена", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(self._form)
        layout.addWidget(buttons)
        # Окно само растёт под кадр и уменьшается без него.
        layout.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)
        self._shown = self._read_fields()
        """Что показывали поля, когда окно открылось."""

    def show_check(self, r: CheckResult) -> None:
        """Показывает ответ проверки камерой; кадр хранится, только пока окно открыто."""
        self._check_button.setEnabled(True)
        if not self.isVisible():
            return
        self._show_answer(
            f"{_CHECK_ANSWERS[r.check]} ({r.seconds:.1f} с)".replace(".", ","),
            QPixmap() if r.frame is None else _draw_frame(r.frame),
        )

    def _ask_check(self) -> None:
        self._check_button.setEnabled(False)
        self._show_answer("", QPixmap())
        self.test_camera.emit(self._camera.currentData())

    def _show_answer(self, text: str, frame: QPixmap) -> None:
        """Заменяет ответ и кадр; пустые места в окне не занимает."""
        self._answer.setText(text)
        self._form.setRowVisible(self._answer, bool(text))
        self._frame.setPixmap(frame)
        self._form.setRowVisible(self._frame, not frame.isNull())

    def _save(self) -> None:
        for box in self._durations.values():
            box.interpretText()
        changed = {
            name: value for name, value in self._read_fields().items() if value != self._shown[name]
        }
        self.saved.emit(replace(self._settings, **changed))
        self.accept()

    def _read_fields(self) -> dict[str, Any]:
        """Значения полей окна по именам настроек."""
        return {
            **{name: box.value() for name, box in self._durations.items()},
            "mode": Mode(self._mode.currentData()),
            "camera": self._camera.currentData(),
            "evening_enabled": self._evening_enabled.isChecked(),
            "evening_time": self._evening_time.time().toString("HH:mm"),
        }


class _MinutesBox(QDoubleSpinBox):
    """Поле для минут: не показывает лишних нулей и понимает точку как запятую."""

    def __init__(self, low: float, high: float) -> None:
        super().__init__()
        # Запятую понимает только русская локаль, а системная может быть другой.
        self.setLocale(QLocale(QLocale.Language.Russian))
        self.setRange(low, high)
        self.setSuffix(" мин")
        self.setSingleStep(min(low, 1))

    def textFromValue(self, value: float) -> str:  # noqa: N802 — имя задаёт Qt
        return number_text(value)

    def validate(self, text: str, position: int) -> tuple[QValidator.State, str, int]:
        # Иначе Qt молча пропустит точку, и 2.5 превратится в 25.
        return super().validate(text.replace(".", ","), position)

    def fixup(self, text: str) -> str:
        # Набрать можно только слишком маленькое число: Qt вернул бы вместо него прежнее.
        return number_text(self.minimum()) + self.suffix() if self.cleanText() else text


def _create_camera_list(chosen: str | None, cameras: list[Camera]) -> QComboBox:
    """Список камер, в котором выбрана chosen, даже если она сейчас не подключена."""
    box = QComboBox()
    box.addItem("Первая рабочая", None)
    # Камеры с одинаковым именем настройка не различает.
    names = dict.fromkeys(camera.name for camera in cameras)
    for name in names:
        box.addItem(name, name)
    if chosen is not None and chosen not in names:
        box.addItem(f"{chosen} (не подключена)", chosen)
    box.setCurrentIndex([box.itemData(index) for index in range(box.count())].index(chosen))
    return box


def _draw_frame(frame: MatLike) -> QPixmap:
    height, width = frame.shape[:2]
    image = QImage(frame.data, width, height, frame.strides[0], QImage.Format.Format_BGR888)
    return QPixmap.fromImage(
        image.scaledToWidth(_FRAME_WIDTH, Qt.TransformationMode.SmoothTransformation)
    )
