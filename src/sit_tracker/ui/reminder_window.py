"""Окно предупреждения о долгом сидении."""

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QCloseEvent, QCursor, QFont, QGuiApplication, QScreen
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from sit_tracker.ui.texts import APP_NAME, reminder_text, snooze_text


class ReminderWindow(QObject):
    """Предупреждение поверх всех окон, которое не забирает фокус у программы, где работает человек.

    Предупреждение на весь экран закрывает каждый монитор, в том числе подключённый позже.
    """

    snoozed = Signal()
    """Человек отложил предупреждение: нажал кнопку или закрыл окно; к этому моменту оно закрыто."""

    def __init__(self) -> None:
        super().__init__()
        self._minutes = 0
        self._repeat_min = 0.0
        self._covers_monitors = False
        """Открыто ли предупреждение на весь экран."""
        self._windows: dict[QScreen, _Window] = {}
        """Открытые окна по мониторам, где они появились."""
        application = QGuiApplication.instance()
        assert isinstance(application, QGuiApplication)
        application.screenAdded.connect(self._cover_added_monitor)
        application.screenRemoved.connect(self._leave_removed_monitor)

    def open(self, minutes: int, fullscreen: bool, repeat_min: float) -> None:
        """Предупреждает о сидении длиной minutes; отложить можно на repeat_min минут.

        Вызывается, только когда предупреждение закрыто.
        """
        self._minutes = minutes
        self._repeat_min = repeat_min
        self._covers_monitors = fullscreen
        if fullscreen:
            for screen in QGuiApplication.screens():
                self._create_window(screen).show_over(screen)
        else:
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            self._create_window(screen).show_in_middle_of(screen)

    def close(self) -> None:
        """Убирает предупреждение, если оно открыто."""
        self._covers_monitors = False
        while self._windows:
            _, window = self._windows.popitem()
            window.remove()

    def _create_window(self, screen: QScreen) -> "_Window":
        window = _Window(reminder_text(self._minutes), snooze_text(self._repeat_min))
        window.snoozed.connect(self._snooze)
        self._windows[screen] = window
        return window

    def _snooze(self) -> None:
        self.close()
        self.snoozed.emit()

    def _cover_added_monitor(self, screen: QScreen) -> None:
        if self._covers_monitors:
            self._create_window(screen).show_over(screen)

    def _leave_removed_monitor(self, screen: QScreen) -> None:
        # Обычное окно с отключённого монитора переносит оконный менеджер.
        if self._covers_monitors:
            self._windows.pop(screen).remove()


class _Window(QWidget):
    """Предупреждение на одном мониторе: крупный текст и кнопка, которую нажимает только мышь."""

    snoozed = Signal()
    """Нажата кнопка, или окно закрывает система."""

    def __init__(self, message: str, snooze_label: str) -> None:
        super().__init__(
            None,
            # Tool: GNOME ставит окно туда, куда просит программа, не даёт ему фокус при
            # появлении и не шлёт уведомление, что окно ждёт внимания.
            Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle(APP_NAME)
        self._message = QLabel(message)
        self._message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._button = QPushButton(snooze_label)
        self._button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._button.clicked.connect(self.snoozed)
        self._layout = QVBoxLayout(self)
        self._layout.addStretch()
        self._layout.addWidget(self._message)
        self._layout.addWidget(self._button, alignment=Qt.AlignmentFlag.AlignCenter)
        self._layout.addStretch()

    def show_over(self, screen: QScreen) -> None:
        """Закрывает монитор целиком."""
        self._set_text_height(screen.size().width() // 20)
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.setGeometry(screen.geometry())
        # Не showFullScreen(): он просит для окна фокус. А после показа GNOME уже не
        # развернёт окно Tool на весь экран.
        self.setWindowState(Qt.WindowState.WindowFullScreen)
        self.show()

    def show_in_middle_of(self, screen: QScreen) -> None:
        """Открывает обычное окно посередине монитора."""
        self._set_text_height(screen.size().width() // 40)
        self.adjustSize()
        place = self.rect()
        place.moveCenter(screen.availableGeometry().center())
        self.move(place.topLeft())
        self.show()

    def remove(self) -> None:
        """Убирает окно без сигнала."""
        self.hide()
        self.deleteLater()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 — имя задаёт Qt
        self.snoozed.emit()
        event.accept()

    def _set_text_height(self, pixels: int) -> None:
        """Задаёт высоту текста; кнопка и отступы ей соразмерны."""
        font = QFont(self.font())
        font.setPixelSize(pixels)
        font.setBold(True)
        self._message.setFont(font)
        font.setPixelSize(pixels // 2)
        font.setBold(False)
        self._button.setFont(font)
        fitting_text = self._button.sizeHint()
        self._button.setMinimumSize(
            fitting_text.width() + pixels, fitting_text.height() + pixels // 2
        )
        self._layout.setContentsMargins(pixels, pixels, pixels, pixels)
        self._layout.setSpacing(pixels)
