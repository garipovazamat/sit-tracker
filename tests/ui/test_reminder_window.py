"""Окно предупреждения на двух мониторах: left 1920×1080 и справа от него right 1280×1024.

Окно не на весь экран открывается на том мониторе, где указатель мыши.
"""

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QCursor, QGuiApplication, QScreen
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QWidget

from sit_tracker.ui.reminder_window import ReminderWindow
from ui_common import button, click, label_texts


class Monitors:
    """Мониторы, которые можно подключать и отключать: Qt без экрана сам этого не умеет."""

    def __init__(self, application: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
        self.left, self.right = application.screens()
        self._application = application
        self._connected = [self.left, self.right]
        monkeypatch.setattr(QGuiApplication, "screens", staticmethod(self._connected.copy))

    def connect(self, screen: QScreen) -> None:
        self._connected.append(screen)
        self._application.screenAdded.emit(screen)

    def disconnect(self, screen: QScreen) -> None:
        self._connected.remove(screen)
        self._application.screenRemoved.emit(screen)


@pytest.fixture
def monitors(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> Monitors:
    """Оба монитора подключены."""
    return Monitors(qapp, monkeypatch)


def window_on(screen: QScreen) -> QWidget | None:
    """Окно, которое человек видит в середине монитора."""
    return QApplication.topLevelAt(screen.geometry().center())


@pytest.mark.parametrize("fullscreen", [False, True])
def test_window_asks_window_manager_not_to_give_it_focus(
    monitors: Monitors, fullscreen: bool
) -> None:
    # arrange
    QCursor.setPos(monitors.left.geometry().center())
    reminder = ReminderWindow()

    # act
    reminder.open(40, fullscreen=fullscreen, repeat_min=5)

    # assert
    window = window_on(monitors.left)
    assert window.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert window.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus


def test_keyboard_does_not_snooze_and_click_does(monitors: Monitors) -> None:
    # arrange
    QCursor.setPos(monitors.left.geometry().center())
    reminder = ReminderWindow()
    snoozed = QSignalSpy(reminder.snoozed)
    reminder.open(40, fullscreen=False, repeat_min=5)
    window = window_on(monitors.left)
    # Экран-заглушка отдаёт окну фокус вопреки его просьбе.
    assert QTest.qWaitForWindowActive(window)

    # act
    for key in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Escape):
        QTest.keyClick(window.windowHandle(), key)
    snoozed_by_keyboard = snoozed.count()
    click(window, "Ещё 5 минут")

    # assert
    assert snoozed_by_keyboard == 0
    assert snoozed.count() == 1
    assert window_on(monitors.left) is None


def test_window_opens_only_on_monitor_with_mouse_pointer(monitors: Monitors) -> None:
    # arrange
    QCursor.setPos(monitors.right.geometry().center())
    reminder = ReminderWindow()

    # act
    reminder.open(40, fullscreen=False, repeat_min=5)

    # assert
    assert window_on(monitors.right) is not None
    assert window_on(monitors.left) is None


def test_fullscreen_reminder_covers_every_monitor(monitors: Monitors) -> None:
    # arrange
    reminder = ReminderWindow()

    # act
    reminder.open(40, fullscreen=True, repeat_min=5)

    # assert
    left, right = window_on(monitors.left), window_on(monitors.right)
    assert left.geometry() == QRect(0, 0, 1920, 1080)
    assert right.geometry() == QRect(1920, 0, 1280, 1024)
    assert label_texts(left) == ["Вы сидите 40 минут. Встаньте"]
    assert label_texts(right) == ["Вы сидите 40 минут. Встаньте"]


def test_reminder_opened_again_shows_new_duration_and_new_snooze_time(monitors: Monitors) -> None:
    # arrange
    QCursor.setPos(monitors.left.geometry().center())
    reminder = ReminderWindow()
    reminder.open(40, fullscreen=False, repeat_min=5)
    reminder.close()

    # act
    reminder.open(50, fullscreen=False, repeat_min=10)

    # assert
    window = window_on(monitors.left)
    assert label_texts(window) == ["Вы сидите 50 минут. Встаньте"]
    assert button(window, "Ещё 10 минут").isVisible()


def test_reminder_closed_by_program_frees_every_monitor_and_is_not_snoozed(
    monitors: Monitors,
) -> None:
    # arrange
    reminder = ReminderWindow()
    snoozed = QSignalSpy(reminder.snoozed)
    reminder.open(40, fullscreen=True, repeat_min=5)

    # act
    reminder.close()

    # assert
    assert [window_on(monitors.left), window_on(monitors.right)] == [None, None]
    assert snoozed.count() == 0


def test_window_closed_by_user_without_button_snoozes_once_and_frees_every_monitor(
    monitors: Monitors,
) -> None:
    # arrange
    reminder = ReminderWindow()
    snoozed = QSignalSpy(reminder.snoozed)
    reminder.open(40, fullscreen=True, repeat_min=5)

    # act: человек закрывает одно из окон средствами рабочего стола
    window_on(monitors.right).close()

    # assert
    assert snoozed.count() == 1
    assert [window_on(monitors.left), window_on(monitors.right)] == [None, None]


def test_monitor_connected_while_fullscreen_reminder_is_open_is_covered_too(
    monitors: Monitors,
) -> None:
    # arrange
    monitors.disconnect(monitors.right)
    reminder = ReminderWindow()
    reminder.open(40, fullscreen=True, repeat_min=5)
    before = window_on(monitors.right)

    # act
    monitors.connect(monitors.right)

    # assert
    assert before is None
    assert window_on(monitors.right).geometry() == QRect(1920, 0, 1280, 1024)


def test_reminder_stays_on_other_monitor_and_is_not_snoozed_when_one_is_disconnected(
    monitors: Monitors,
) -> None:
    # arrange
    reminder = ReminderWindow()
    snoozed = QSignalSpy(reminder.snoozed)
    reminder.open(40, fullscreen=True, repeat_min=5)

    # act
    monitors.disconnect(monitors.right)

    # assert
    assert window_on(monitors.right) is None
    assert window_on(monitors.left).geometry() == QRect(0, 0, 1920, 1080)
    assert snoozed.count() == 0


def test_monitor_connected_after_fullscreen_reminder_closed_stays_free(monitors: Monitors) -> None:
    # arrange
    monitors.disconnect(monitors.right)
    reminder = ReminderWindow()
    reminder.open(40, fullscreen=True, repeat_min=5)
    reminder.close()

    # act
    monitors.connect(monitors.right)

    # assert
    assert window_on(monitors.right) is None


def test_reminder_that_is_not_fullscreen_stays_only_on_its_monitor_when_other_is_connected(
    monitors: Monitors,
) -> None:
    # arrange
    monitors.disconnect(monitors.right)
    QCursor.setPos(monitors.left.geometry().center())
    reminder = ReminderWindow()
    reminder.open(40, fullscreen=False, repeat_min=5)

    # act
    monitors.connect(monitors.right)

    # assert
    assert window_on(monitors.left) is not None
    assert window_on(monitors.right) is None
