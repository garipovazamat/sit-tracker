"""Окно предупреждения на двух мониторах: left и right."""

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QCursor, QGuiApplication, QScreen
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QWidget

from sit_tracker.ui.reminder_window import ReminderWindow
from ui_common import click, label_texts


def window_on(screen: QScreen) -> QWidget | None:
    """Окно, которое человек видит в середине монитора."""
    return QApplication.topLevelAt(screen.geometry().center())


@pytest.mark.parametrize("fullscreen", [False, True])
def test_window_asks_window_manager_not_to_give_it_focus(
    qapp: QApplication, fullscreen: bool
) -> None:
    # arrange
    left, _ = qapp.screens()
    QCursor.setPos(left.geometry().center())
    reminder = ReminderWindow()

    # act
    reminder.open(40, fullscreen=fullscreen, repeat_min=5)

    # assert
    window = window_on(left)
    assert window.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert window.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus


def test_keyboard_does_not_snooze_and_click_does(qapp: QApplication) -> None:
    # arrange
    left, _ = qapp.screens()
    QCursor.setPos(left.geometry().center())
    reminder = ReminderWindow()
    snoozed = QSignalSpy(reminder.snoozed)
    reminder.open(40, fullscreen=False, repeat_min=5)
    window = window_on(left)

    # act: клавиши приходят прямо в окно, будто фокус всё-таки достался ему
    QTest.keyClick(window.windowHandle(), Qt.Key.Key_Space)
    QTest.keyClick(window.windowHandle(), Qt.Key.Key_Return)
    QTest.keyClick(window.windowHandle(), Qt.Key.Key_Enter)
    snoozed_by_keyboard = snoozed.count()
    click(window, "Ещё 5 минут")

    # assert
    assert snoozed_by_keyboard == 0
    assert snoozed.count() == 1
    assert window_on(left) is None


def test_fullscreen_reminder_covers_every_monitor_until_program_closes_it(
    qapp: QApplication,
) -> None:
    # arrange
    left, right = qapp.screens()
    reminder = ReminderWindow()
    snoozed = QSignalSpy(reminder.snoozed)

    # act
    reminder.open(40, fullscreen=True, repeat_min=5)
    covered = {screen.name(): window_on(screen).geometry() for screen in (left, right)}
    texts = {screen.name(): label_texts(window_on(screen)) for screen in (left, right)}
    reminder.close()

    # assert
    assert covered == {"left": QRect(0, 0, 1920, 1080), "right": QRect(1920, 0, 1280, 1024)}
    assert texts == {
        "left": ["Вы сидите 40 минут. Встаньте"],
        "right": ["Вы сидите 40 минут. Встаньте"],
    }
    assert [window_on(left), window_on(right)] == [None, None]
    assert snoozed.count() == 0


def test_closing_one_window_by_system_snoozes_once_and_frees_every_monitor(
    qapp: QApplication,
) -> None:
    # arrange: в ответ на сигнал программа, как и в работе, сама закрывает предупреждение
    left, right = qapp.screens()
    reminder = ReminderWindow()
    snoozed = QSignalSpy(reminder.snoozed)
    reminder.snoozed.connect(reminder.close)
    reminder.open(40, fullscreen=True, repeat_min=5)

    # act
    window_on(right).close()

    # assert
    assert snoozed.count() == 1
    assert [window_on(left), window_on(right)] == [None, None]


def test_fullscreen_reminder_follows_monitors_connected_and_disconnected_while_it_is_open(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    # arrange: сначала подключён только left
    left, right = qapp.screens()
    connected = [left]
    monkeypatch.setattr(QGuiApplication, "screens", staticmethod(connected.copy))
    reminder = ReminderWindow()
    snoozed = QSignalSpy(reminder.snoozed)
    reminder.open(40, fullscreen=True, repeat_min=5)
    before = window_on(right)

    # act
    connected.append(right)
    qapp.screenAdded.emit(right)
    after_connecting = window_on(right).geometry()
    connected.remove(right)
    qapp.screenRemoved.emit(right)

    # assert
    assert before is None
    assert after_connecting == QRect(1920, 0, 1280, 1024)
    assert window_on(right) is None
    assert window_on(left).geometry() == QRect(0, 0, 1920, 1080)
    assert snoozed.count() == 0


def test_monitor_connected_after_closing_stays_free(qapp: QApplication) -> None:
    # arrange
    _, right = qapp.screens()
    reminder = ReminderWindow()
    reminder.open(40, fullscreen=True, repeat_min=5)
    reminder.close()

    # act
    qapp.screenAdded.emit(right)

    # assert
    assert window_on(right) is None


def test_monitor_connected_while_small_window_is_open_stays_free(qapp: QApplication) -> None:
    # arrange
    left, right = qapp.screens()
    QCursor.setPos(left.geometry().center())
    reminder = ReminderWindow()
    reminder.open(40, fullscreen=False, repeat_min=5)

    # act
    qapp.screenAdded.emit(right)

    # assert
    assert window_on(left) is not None
    assert window_on(right) is None
