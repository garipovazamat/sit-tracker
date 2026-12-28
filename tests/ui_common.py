"""Общее для тестов интерфейса: состояние программы и поиск в окне по подписям."""

from collections import defaultdict
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QPushButton, QTableWidget, QWidget

from common import SITTING
from sit_tracker.controller import Status
from sit_tracker.presence import State
from sit_tracker.settings import Mode


def make_status(
    state: State = SITTING,
    minutes: int = 0,
    limit_min: float = 30,
    fault: bool = False,
    today_s: float = 0,
    stood: int = 0,
    mode: Mode = Mode.SOFT,
    paused_until: float | None = None,
    wellbeing_unanswered: bool = False,
) -> Status:
    return Status(
        state,
        minutes,
        limit_min,
        fault,
        today_s,
        stood,
        mode,
        paused_until,
        wellbeing_unanswered,
    )


def label_texts(window: QWidget) -> list[str]:
    return [label.text() for label in window.findChildren(QLabel)]


def visible_texts(window: QWidget) -> list[str]:
    """Подписи, которые видны в окне сейчас."""
    texts = defaultdict(list)
    for label in window.findChildren(QLabel):
        texts[label.isVisible()].append(label.text())
    return texts[True]


def table_rows(window: QWidget) -> list[list[str]]:
    """Строки таблицы окна сверху вниз."""
    table = window.findChild(QTableWidget)
    return [
        [table.item(row, column).text() for column in range(table.columnCount())]
        for row in range(table.rowCount())
    ]


def field(window: QWidget, label: str) -> Any:
    """Поле, к которому относится подпись label."""
    return {found.text(): found.buddy() for found in window.findChildren(QLabel)}[label]


def button(window: QWidget, text: str) -> QPushButton:
    return {found.text(): found for found in window.findChildren(QPushButton)}[text]


def click(window: QWidget, text: str) -> None:
    """Щелчок мышью по кнопке с подписью text."""
    QTest.mouseClick(button(window, text), Qt.MouseButton.LeftButton)
