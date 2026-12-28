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
    QWidget,
)

from sit_tracker.camera import Camera, CheckResult
from sit_tracker.settings import RANGES, Mode, Settings
from sit_tracker.ui.texts import APP_NAME, MODE_NAMES, check_text, number_text

_DURATION_LABELS = {
    "limit_min": "Предупреждать после",
    "repeat_min": "Повторять каждые",
    "camera_after_min": "Проверять камерой после бездействия",
    "camera_every_min": "Повторять проверку камерой каждые",
    "confirm_min": "Подтверждать уход в течение",
    "no_input_limit_min": "Считать ушедшим без ввода через",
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
        form = QFormLayout()
        self._durations = {name: _MinutesBox(*RANGES[name]) for name in _DURATION_LABELS}
        for name, box in self._durations.items():
            box.setValue(getattr(settings, name))
            form.addRow(_DURATION_LABELS[name], box)
        self._mode = QComboBox()
        for mode, mode_name in MODE_NAMES.items():
            self._mode.addItem(mode_name, mode)
        self._mode.setCurrentText(MODE_NAMES[settings.mode])
        form.addRow("Режим предупреждений", self._mode)
        self._sound_enabled = QCheckBox("включён")
        self._sound_enabled.setChecked(settings.sound_enabled)
        form.addRow("Звук уведомлений", self._sound_enabled)
        self._camera = _create_camera_list(settings.camera, cameras)
        form.addRow("Камера", self._camera)

        self._check = _CameraCheck()
        self._check.asked.connect(self._ask_check)
        self.finished.connect(self._check.clear)
        form.addRow("", self._check)
        evening_fields = self._create_evening_fields(settings)
        evening_label = QLabel("Вечерний вопрос")
        evening_label.setBuddy(self._evening_enabled)
        form.addRow(evening_label, evening_fields)
        buttons = QDialogButtonBox()
        buttons.addButton("Сохранить", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Отмена", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)
        # Окно само растёт под кадр и уменьшается без него.
        layout.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)
        self._shown = self._read_fields()
        """Что показывали поля, когда окно открылось."""

    def _create_evening_fields(self, settings: Settings) -> QHBoxLayout:
        self._evening_enabled = QCheckBox("включён")
        self._evening_enabled.setChecked(settings.evening_enabled)
        self._evening_time = QTimeEdit(QTime.fromString(settings.evening_time, "HH:mm"))
        self._evening_time.setDisplayFormat("HH:mm")
        self._evening_time.setEnabled(settings.evening_enabled)
        self._evening_enabled.toggled.connect(self._evening_time.setEnabled)
        fields = QHBoxLayout()
        fields.addWidget(self._evening_enabled)
        fields.addWidget(self._evening_time)
        fields.addStretch()
        return fields

    def show_check(self, r: CheckResult) -> None:
        """Показывает ответ проверки камерой; кадр хранится, только пока окно открыто."""
        self._check.show_answer(r)

    def _ask_check(self) -> None:
        self.test_camera.emit(self._camera.currentData())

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
            "sound_enabled": self._sound_enabled.isChecked(),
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
        # Слишком большое число набрать нельзя, а вместо слишком маленького Qt вернул бы прежнее.
        return number_text(self.minimum()) + self.suffix() if self.cleanText() else text


class _CameraCheck(QWidget):
    """Кнопка проверки камеры, а под ней ответ и кадр, пока они есть."""

    asked = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._button = QPushButton("Проверить камеру")
        self._button.setAutoDefault(False)
        self._button.clicked.connect(self._ask)
        self._answer = QLabel()
        self._frame = QLabel()
        self._frame.setObjectName("frame")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._button)
        layout.addWidget(self._answer)
        layout.addWidget(self._frame)
        self.clear()

    def show_answer(self, r: CheckResult) -> None:
        """Показывает ответ вместо прежнего; если окно уже закрыто, ничего не хранит."""
        self._button.setEnabled(True)
        if self.isVisible():
            frame = QPixmap() if r.frame is None else _draw_frame(r.frame)
            self._replace(check_text(r.check, r.seconds), frame)

    def clear(self) -> None:
        """Убирает ответ и кадр."""
        self._replace("", QPixmap())

    def _ask(self) -> None:
        self._button.setEnabled(False)
        self.clear()
        self.asked.emit()

    def _replace(self, answer: str, frame: QPixmap) -> None:
        self._answer.setText(answer)
        self._answer.setVisible(bool(answer))
        self._frame.setPixmap(frame)
        self._frame.setVisible(not frame.isNull())


def _create_camera_list(chosen: str | None, cameras: list[Camera]) -> QComboBox:
    """Список камер, в котором выбрана chosen, даже если она сейчас не подключена."""
    # Камеры с одинаковым именем настройка не различает.
    labels: dict[str | None, str] = {None: "Первая рабочая"}
    labels.update((camera.name, camera.name) for camera in cameras)
    labels.setdefault(chosen, f"{chosen} (не подключена)")
    box = QComboBox()
    for name, label in labels.items():
        box.addItem(label, name)
    box.setCurrentIndex(list(labels).index(chosen))
    return box


def _draw_frame(frame: MatLike) -> QPixmap:
    height, width = frame.shape[:2]
    image = QImage(frame.data, width, height, frame.strides[0], QImage.Format.Format_BGR888)
    return QPixmap.fromImage(
        image.scaledToWidth(_FRAME_WIDTH, Qt.TransformationMode.SmoothTransformation)
    )
