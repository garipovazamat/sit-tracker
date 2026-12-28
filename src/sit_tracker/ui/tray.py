"""Иконка в трее и её меню."""

from datetime import tzinfo

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPainterPath,
    QPixmap,
    QTransform,
    qGray,
)
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from sit_tracker.controller import Status
from sit_tracker.presence import State
from sit_tracker.settings import Mode
from sit_tracker.ui.texts import MODE_NAMES, IconSpec, icon_spec, state_text, today_text

_ICON_SIZES = (22, 32, 44, 64)
"""Размеры иконки в точках: для обычных экранов и экранов двойной плотности."""
_GRID = 22
"""Сторона квадрата, в координатах которого нарисована иконка любого размера."""


class Tray(QSystemTrayIcon):
    """Иконка в трее с меню; до первого show_status у неё нет картинки."""

    mode_chosen = Signal(Mode)
    pause_chosen = Signal(object)
    """Длина паузы в минутах; None — до включения."""
    resume_chosen = Signal()
    wellbeing_clicked = Signal()
    settings_clicked = Signal()
    journal_clicked = Signal()
    export_clicked = Signal()
    quit_clicked = Signal()

    def __init__(self, tz: tzinfo | None = None) -> None:
        """tz — пояс времени в меню; None — пояс системы."""
        super().__init__()
        self._tz = tz
        self._drawn: IconSpec | None = None
        """Вид иконки, которая сейчас в трее."""
        # QSystemTrayIcon не становится владельцем меню.
        self._menu = QMenu()
        self._state = self._menu.addAction("")
        self._state.setEnabled(False)
        self._today = self._menu.addAction("")
        self._today.setEnabled(False)
        self._menu.addAction("Режим:").setEnabled(False)
        self._modes = self._add_modes()
        self._pause = self._add_pause_menu()
        self._resume = self._menu.addAction("Продолжить")
        self._resume.triggered.connect(self.resume_chosen)
        self._wellbeing = self._menu.addAction("Как вы себя чувствуете?…")
        self._wellbeing.triggered.connect(self.wellbeing_clicked)
        self._menu.addAction("Настройки…").triggered.connect(self.settings_clicked)
        self._menu.addAction("Журнал…").triggered.connect(self.journal_clicked)
        self._menu.addAction("Выгрузить в CSV…").triggered.connect(self.export_clicked)
        self._menu.addAction("Выход").triggered.connect(self.quit_clicked)
        self.setContextMenu(self._menu)

    def _add_modes(self) -> dict[Mode, QAction]:
        group = QActionGroup(self._menu)
        modes = {
            mode: group.addAction(self._menu.addAction(name)) for mode, name in MODE_NAMES.items()
        }
        for mode, item in modes.items():
            item.setCheckable(True)
            item.setData(mode)
        # triggered, в отличие от toggled, приходит только от человека, а не от show_status.
        group.triggered.connect(self._choose_mode)
        return modes

    def _choose_mode(self, item: QAction) -> None:
        self.mode_chosen.emit(Mode(item.data()))

    def _add_pause_menu(self) -> QMenu:
        pause = self._menu.addMenu("Пауза")
        for text, minutes in (("30 минут", 30), ("1 час", 60), ("До включения", None)):
            pause.addAction(text).setData(minutes)
        pause.triggered.connect(self._choose_pause)
        return pause

    def _choose_pause(self, item: QAction) -> None:
        self.pause_chosen.emit(item.data())

    def show_status(self, s: Status) -> None:
        """Обновляет иконку и меню."""
        spec = icon_spec(s)
        if spec != self._drawn:
            self._drawn = spec
            self.setIcon(_draw_icon(spec))
        self._state.setText(state_text(s, self._tz))
        self._today.setText(today_text(s.today_s, s.stood))
        self._modes[s.mode].setChecked(True)
        paused = s.state is State.PAUSED
        self._pause.menuAction().setVisible(not paused)
        self._resume.setVisible(paused)
        self._wellbeing.setVisible(s.wellbeing_unanswered)


def _draw_icon(spec: IconSpec) -> QIcon:
    icon = QIcon()
    for size in _ICON_SIZES:
        icon.addPixmap(_draw_pixmap(spec, size))
    return icon


def _draw_pixmap(spec: IconSpec, size: int) -> QPixmap:
    """Цветной квадрат с крупным текстом; знак неисправности — в правом верхнем углу."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.scale(size / _GRID, size / _GRID)
    painter.setBrush(QColor(spec.color))
    painter.drawRoundedRect(QRectF(0, 0, _GRID, _GRID), 4, 4)
    painter.setBrush(_contrasting(QColor(spec.color)))
    if spec.badge:
        painter.drawPath(_fit_text(spec.text, QRectF(1.5, 10, 19, 10.5)))
        painter.setBrush(QColor("white"))
        painter.drawEllipse(QRectF(12.5, 0.5, 9, 9))
        painter.setBrush(QColor("#b00020"))
        painter.drawPath(_fit_text("!", QRectF(12.5, 1.75, 9, 6.5)))
    else:
        painter.drawPath(_fit_text(spec.text, QRectF(1.5, 4, 19, 14)))
    painter.end()
    return pixmap


def _contrasting(background: QColor) -> QColor:
    """Белый или почти чёрный — тот, что лучше виден на фоне."""
    return QColor("#1c1c1c" if qGray(background.rgb()) > 150 else "white")


def _fit_text(text: str, area: QRectF) -> QPainterPath:
    """Контур текста с цифрами высотой area посередине area; длинный текст сжат по ширине."""
    path, digit = QPainterPath(), QPainterPath()
    font = QFont()
    font.setBold(True)
    font.setPixelSize(100)
    path.addText(QPointF(0, 0), font, text)
    digit.addText(QPointF(0, 0), font, "0")
    text_box, digit_box = path.boundingRect(), digit.boundingRect()
    scale = area.height() / digit_box.height()
    placing = QTransform()
    placing.translate(area.center().x(), area.center().y())
    placing.scale(min(scale, area.width() / text_box.width()), scale)
    placing.translate(-text_box.center().x(), -digit_box.center().y())
    return placing.map(path)
